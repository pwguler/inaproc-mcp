# inaproc-mcp

Remote MCP server for read-only SQL over Indonesian public-procurement data from
[data.inaproc.id](https://data.inaproc.id): **RUP** plans and **realisasi** spend for 2022-2027, plus
Jev-scored packages and package details. It runs on Cloudflare Workers and queries Iceberg tables in
Cloudflare R2 through Basin SQL, so there is no server to keep and it works from any machine.

- Endpoint: `https://inaproc-mcp.pwguler.workers.dev/mcp` (streamable HTTP, JSON responses, stateless)
- Auth: `Authorization: Bearer <TOKEN>`. Requests without it get HTTP 401.
- Tools: `query_sql`, `list_tables`, `describe_table`
- Data: 12 tables in namespace `inaproc`, all partitioned by `tahun`. See [docs/GUIDE.md](docs/GUIDE.md)
  for the column dictionary, join keys, example queries and the Basin SQL dialect limits.

## Architecture

```mermaid
flowchart LR
  A["data.inaproc.id<br/>4 views + detail pages"] -->|"crawler/<br/>crawl.py"| B["Cloudflare R2 bucket inaproc<br/>view=*/tahun=*/part-0.parquet"]
  B -->|"loader/load.py<br/>DuckDB -> PyIceberg"| C["Basin Catalog Iceberg<br/>ns inaproc: rup, rup_kegiatan,<br/>realisasi, realisasi_rup"]
  A2["jev/ scoring"] --> D["local Jev scores +<br/>fetched package details"]
  D -->|"loader/load_local.py"| C
  C -->|"Basin SQL REST"| E["Cloudflare Worker inaproc-mcp<br/>bearer check, SQL guard"]
  E -->|"MCP JSON-RPC over HTTP"| F["Claude Code / Cursor / pi /<br/>any MCP client"]
```

The crawl writes Hive-partitioned Parquet to R2 and is read-only afterwards. The loader rewrites it into
one Iceberg table per view (a single `satker` column, one schema per table) and adds the derived
`packages` and `packagedetails_*` tables. The Worker holds no state: it validates the bearer token,
accepts one read-only statement, calls Basin SQL, and returns at most 5,000 rows.

## Layout

| path | what |
|---|---|
| `worker/src/index.js` | the Worker: MCP JSON-RPC, bearer check, SQL guard, Basin SQL REST call |
| `worker/wrangler.toml` | Worker config: `ACCOUNT_ID`, `BUCKET` vars; secrets `MCP_TOKEN`, `BASIN_TOKEN` |
| `worker/test.mjs` | `node worker/test.mjs`: guard, auth and MCP flow against a mocked Basin SQL |
| `crawler/crawl.py` | the crawl: `lookups`, `exports`, `details`, `build`, `verify`, resumable per unit |
| `crawler/inaproc.py` | site client: request signing, paging, async export jobs, SSE, GCS download |
| `crawler/proxy.py` | proxy pool from `INAPROC_PROXIES` |
| `crawler/uploader/` | R2 client and the sorted Hive-layout upload the loader reads |
| `crawler/status.py`, `done_check.py`, `test_details.py` | progress table, built-file check, self-check |
| `jev/` | Jev category and relevance scoring that fills `packages` |
| `loader/load.py` | crawl Parquet -> Iceberg tables (one transaction per `tahun`) |
| `loader/load_local.py` | local Jev scores and package details -> `packages`, `packagedetails_*` |
| `loader/build_packages_extra.py` | builds `derived/packages_extra.parquet` (RUP at Rp 100-500 juta) |
| `scripts/finish.sh` | enable the catalog, load all tables, set the Worker secret, run the done check |
| `scripts/donecheck.sh` | live check: 401 without a token, then initialize, `list_tables`, a real query |
| `scripts/recon.py` | cross-checks the loaded tables against the local crawl parquet |
| `scripts/progress.sh` | live crawl progress bars |
| `docs/GUIDE.md` | client setup, data dictionary, join rates, 12 tested queries, dialect limits |
| `docs/decisions.md` | why the MCP is built this way, costs, and the problems hit along the way |

## Stack

Cloudflare Workers (plain JS, no framework) · Cloudflare R2 + Basin Catalog (Iceberg REST) · Basin SQL
(DataFusion dialect) · DuckDB · PyIceberg/pyarrow · Python 3 (`uv`) · curl_cffi for the crawl · Wrangler 4.

## Setup

Prerequisites: Node.js 20+, `uv`, a Cloudflare account with the R2 bucket `inaproc`.

1. **Cloudflare API tokens** (Account API tokens, both scoped to bucket `inaproc`):

   | file at repo root | permissions | used by |
   |---|---|---|
   | `catalog_token` | R2 Storage Write, R2 Data Catalog Write, R2 SQL Read | the loader (can be deleted after loading) |
   | `basin_token` | R2 Storage Read, R2 Data Catalog Read, R2 SQL Read | the Worker |
   | `token` | none (a value you invent) | the MCP client bearer token |

   ```bash
   install -m 600 /dev/null catalog_token basin_token token
   printf '%s' '<generated-client-token>' > token
   ```

2. **Worker vars.** Set `ACCOUNT_ID` in `worker/wrangler.toml` to your Cloudflare account id.

3. **Catalog and tables.**

   ```bash
   export CF_ACCOUNT_ID=<your-cloudflare-account-id>
   ./scripts/finish.sh
   ```

   `finish.sh` enables Basin Catalog on the bucket, runs `loader/load.py`, sets the `BASIN_TOKEN`
   Worker secret, and runs the done check. `CF_API_TOKEN_FILE` points at a token that may deploy
   Workers and set secrets.

4. **Deploy** (only if you changed the Worker):

   ```bash
   cd worker && CLOUDFLARE_API_TOKEN=$(cat "$CF_API_TOKEN_FILE") npx wrangler deploy
   ```

Configuration is environment-driven, with defaults for the original single-machine layout:

| env | default | used by |
|---|---|---|
| `CF_ACCOUNT_ID` | required | loader, `finish.sh` |
| `R2_BUCKET` | `inaproc` | loader, crawler upload |
| `INAPROC_DATA` | `<repo>/data` (crawler), `$INAPROC_PROJECT/data` (loaders) | crawl output; loader and recon input |
| `INAPROC_PROJECT` | `~/handoffs/inaproc-realisasi` | loader, recon, Jev (`data/`, `jev/`, `report/`) |
| `INAPROC_MCP` | `~/handoffs/inaproc-mcp` | loader output dir for `packages_extra.parquet` |
| `INAPROC_PROXIES` | empty (direct) | crawl proxy pool |
| `INAPROC_PROXY_LABEL` | `-` | `crawler/status.py` display column |
| `INAPROC_CF_TOKEN_FILE` | `~/handoffs/belajar-web/context/cf_api_token` | `crawler/uploader/r2.py` |
| `CATALOG_TOKEN_FILE` | `~/handoffs/inaproc-mcp/catalog_token` | loader |
| `R2_API_TOKEN_FILE` | `~/handoffs/belajar-web/context/cf_api_token` | `load.py` (R2 read) |
| `CF_API_TOKEN_FILE` | `~/handoffs/belajar-web/context/cf_api_token` | `finish.sh` |
| `OPENROUTER_ENV` | `~/.config/openrouter/env` | `jev/jevlib.py` key file |
| `MCP_URL` | the live deployment | `recon.py`, `donecheck.sh` |
| `MCP_TOKEN_FILE` | `./token` | `recon.py`, `donecheck.sh` |

## Calling the MCP

Generic client: URL `https://inaproc-mcp.pwguler.workers.dev/mcp`, header `Authorization: Bearer <TOKEN>`.
Raw JSON-RPC:

```bash
curl -s https://inaproc-mcp.pwguler.workers.dev/mcp \
  -H "Authorization: Bearer $(cat token)" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"query_sql","arguments":{"sql":"SELECT tahun, count(*) AS n FROM inaproc.rup GROUP BY tahun ORDER BY tahun"}}}'
```

Claude Code:

```bash
claude mcp add --transport http --scope user inaproc https://inaproc-mcp.pwguler.workers.dev/mcp \
  --header "Authorization: Bearer <TOKEN>"
```

pi:

```bash
pi mcp add inaproc --url https://inaproc-mcp.pwguler.workers.dev/mcp --bearer-token-env-var INAPROC_MCP_TOKEN
export INAPROC_MCP_TOKEN=$(cat token)
```

Cursor, Codex CLI and Claude Desktop (via `mcp-remote`) are covered in [docs/GUIDE.md](docs/GUIDE.md).

## Tables

Namespace `inaproc`, partitioned by `tahun` (INT, 2022-2027). Filter on `tahun`: billing is per byte
scanned with a 10 MB minimum per query.

| table | grain | key | value columns |
|---|---|---|---|
| `rup` | planned package (RUP Anggaran) | `kode_rup` | `total_nilai` |
| `rup_kegiatan` | planned package (RUP Kegiatan, second view) | `kode_rup` | `total_nilai` |
| `realisasi` | realized transaction line | `kode_paket` + `sumber_transaksi` | `nilai_pagu`, `total_nilai`, `nilai_pdn`, `nilai_umk` |
| `realisasi_rup` | plan vs actual per RUP | `kode_rup` | `nilai_pagu_perencanaan`, `nilai_realisasi` |
| `packages` | filtered package with a Jev category and 0-100 relevance | `source` + `tahun` + `kode` | `value` |
| `packagedetails_rup`, `packagedetails_rup_sumber_dana` | RUP detail and its funding lines | `kode_rup` | `total_pagu`, `pagu` |
| `packagedetails_tender`, `packagedetails_tender_jadwal` | tender header and schedule stages | `kode_paket` (+ `urutan`) | `nilai_pagu`, `nilai_hps` |
| `packagedetails_ekatalog_barang`, `_pesanan`, `_rup` | e-katalog items, order header, RUP lines | `kode_paket` (+ `kode_rup`) | `harga_satuan`, `subtotal`, `total_tagihan` |

Data quirks that bite: `satker` is `coalesce(nama_satuan_kerja, nama_satker)` (use it, both originals
are kept); `kode_rup` and `kode_realisasi` can hold `;`- or `,`-separated lists; RUP 2022-2023 repeats
some `kode_rup` for unrelated packages; realisasi `kode_paket` is only unique together with
`sumber_transaksi`; RUP values (plans) and realisasi values (spend) are different measures and must
never be added together. Details in [docs/GUIDE.md](docs/GUIDE.md#gotchas).

## Operations

Crawl (see `crawler/README.md` for families of commands, resume and refresh):

```bash
cd crawler
python crawl.py exports --views realisasi
python crawl.py build
python uploader/repack_upload.py      # sorted Hive layout into R2, what the loader reads
```

Refresh after a new crawl: rerun `loader/load.py`. A `tahun` whose row count already matches is skipped;
a changed year is replaced in one transaction (`table.transaction()` deletes it and re-appends), so a
partial year never lands.

Refresh the derived tables after new Jev scores or package details:

```bash
uv run -q --with duckdb python loader/build_packages_extra.py
uv run -q --with 'pyiceberg[pyarrow]' --with duckdb python loader/load_local.py
```

Rotate the client token: write a new value to `token`, then
`cd worker && npx wrangler secret put MCP_TOKEN < token`.

Cost: storage is a few GB over the 10 GB free tier (about $0.03/month) and Basin SQL bills per byte
scanned (10 MB minimum per query). A thousand 50 MB queries is about $0.10/month. The Worker fits the
free plan. See [docs/decisions.md](docs/decisions.md).

## Not in this repo

- Crawl data, built parquet, `derived/*.parquet`, logs, tokens and `.env` files are git-ignored.
  `crawler/README.md` says how to produce the data, `jev/README.md` how to score it.
