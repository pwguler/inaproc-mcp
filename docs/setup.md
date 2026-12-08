# Setup and operations

Everything the deployed service needs: tokens, Worker config, loading the tables, refreshing them, and
what it costs. To connect a client instead, read [guide.md](guide.md).

## Prerequisites

Node.js 20+, `uv`, and a Cloudflare account with the R2 bucket `inaproc`. The Worker uses `npx wrangler`.

## 1. Cloudflare API tokens

Account API tokens, both scoped to bucket `inaproc`:

| file at repo root | permissions | used by |
|---|---|---|
| `catalog_token` | R2 Storage Write, R2 Data Catalog Write, R2 SQL Read | the loader (can be deleted after loading) |
| `basin_token` | R2 Storage Read, R2 Data Catalog Read, R2 SQL Read | the Worker |
| `token` | none (a value you invent) | the MCP client bearer token |

```bash
install -m 600 /dev/null catalog_token basin_token token
printf '%s' '<generated-client-token>' > token
```

All three are git-ignored.

## 2. Worker vars

Set `ACCOUNT_ID` in `worker/wrangler.toml` to your Cloudflare account id. Secrets (`MCP_TOKEN`,
`BASIN_TOKEN`) are set by `finish.sh` or by `wrangler secret put`, never in the file.

## 3. Catalog and tables

```bash
export CF_ACCOUNT_ID=<your-cloudflare-account-id>
./scripts/finish.sh
```

`finish.sh` enables Basin Catalog on the bucket, runs `loader/load.py`, sets the `BASIN_TOKEN` Worker
secret, and runs `scripts/done_check.sh` (401 without a token, then initialize, `list_tables`, a real
query). `CF_API_TOKEN_FILE` points at a token that may deploy Workers and set secrets.

## 4. Deploy

Only when the Worker changed:

```bash
cd worker && CLOUDFLARE_API_TOKEN=$(cat "$CF_API_TOKEN_FILE") npx wrangler deploy
```

## Configuration

Environment-driven. Defaults are relative to the repo root, and every command runs from there:

| env | default | used by |
|---|---|---|
| `CF_ACCOUNT_ID` | required | loader, `finish.sh` |
| `R2_BUCKET` | `inaproc` | loader, crawler upload |
| `INAPROC_DATA` | `./data` | crawl output; Jev, loader and recon input |
| `INAPROC_JEV` | `$INAPROC_DATA/jev` | Jev work dir: scores, cache, `packages_scored.parquet` |
| `INAPROC_REPORT` | `$INAPROC_DATA/report` | `loader/build_packages_extra.py` candidate lists |
| `INAPROC_PROXIES` | empty (direct) | crawl proxy pool |
| `INAPROC_PROXY_LABEL` | `-` | `crawler/status.py` display column |
| `INAPROC_CF_TOKEN_FILE` | `./cf_api_token` | `crawler/uploader/r2.py` |
| `CATALOG_TOKEN_FILE` | `./catalog_token` | loader |
| `R2_API_TOKEN_FILE` | `./r2_api_token` | `load.py` (R2 read) |
| `CF_API_TOKEN_FILE` | `./cf_api_token` | `finish.sh` |
| `OPENROUTER_ENV` | `~/.config/openrouter/env` | `jev/jevlib.py` key file |
| `MCP_URL` | the live deployment | `recon.py`, `done_check.sh` |
| `MCP_TOKEN_FILE` | `./token` | `recon.py`, `done_check.sh` |

`loader/build_packages_extra.py` writes `derived/packages_extra.parquet` at the repo root.
A starting `.env` is in [`.env.example`](../.env.example). Copy it to `.env`, point the token files at
wherever they live, and load it into the shell with `set -a; . ./.env; set +a`.

## Operations

Crawl (families of commands, resume and refresh: [crawler.md](crawler.md)):

```bash
python -m crawler.crawl exports --views realisasi
python -m crawler.crawl build
python crawler/uploader/repack_upload.py   # sorted Hive layout into R2, what the loader reads
```

Refresh tables after a new crawl: rerun `loader/load.py`. A `tahun` whose row count already matches is
skipped; a changed year is replaced in one transaction (`table.transaction()` deletes it and re-appends),
so a partial year never lands.

Refresh the derived tables after new Jev scores or package details:

```bash
uv run -q --with duckdb python loader/build_packages_extra.py
uv run -q --with 'pyiceberg[pyarrow]' --with duckdb python loader/load_local.py
```

Rotate the client token: write a new value to `token`, then
`cd worker && npx wrangler secret put MCP_TOKEN < token`.

## Cost

Storage is a few GB over the 10 GB free tier (about $0.03/month) and Basin SQL bills per byte scanned
(10 MB minimum per query). A thousand 50 MB queries is about $0.10/month. The Worker fits the free plan.
The per-item breakdown is in [decisions/mcp.md](decisions/mcp.md#expected-monthly-cost-bucket-is-about-10-gb).

## Not in this repo

Crawl data, built parquet, `derived/*.parquet`, logs, tokens and `.env` files are git-ignored.
[crawler.md](crawler.md) says how to produce the data, [jev.md](jev.md) how to score it.
