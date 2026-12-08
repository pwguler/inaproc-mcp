# Architecture

Four stages, each one an independent job that can be rerun without touching the others.

```mermaid
flowchart LR
  A["data.inaproc.id<br/>4 views + detail pages"] -->|"crawler/crawl.py"| B["Cloudflare R2 bucket inaproc<br/>view=*/tahun=*/part-0.parquet"]
  B -->|"loader/load.py<br/>DuckDB -> PyIceberg"| C["Basin Catalog Iceberg<br/>ns inaproc: rup, rup_kegiatan,<br/>realisasi, realisasi_rup"]
  A2["jev/ scoring"] --> D["local Jev scores +<br/>fetched package details"]
  D -->|"loader/load_local.py"| C
  C -->|"Basin SQL REST"| E["Cloudflare Worker inaproc-mcp<br/>bearer check, SQL guard"]
  E -->|"MCP JSON-RPC over HTTP"| F["Claude Code / Cursor / pi /<br/>any MCP client"]
```

- **Crawl.** Writes Hive-partitioned Parquet to R2, then reads nothing back. Details: [crawler.md](crawler.md).
- **Load.** Rewrites that Parquet into one Iceberg table per view: a single `satker` column, one schema
  per table. `loader/load_local.py` adds the derived `packages` and `packagedetails_*` tables.
- **Serve.** The Worker holds no state. It validates the bearer token, accepts one read-only statement,
  calls Basin SQL, and returns at most 5,000 rows.
- **Read.** Any MCP client. Setup, endpoint and tools: [guide.md](guide.md).

The crawl output stays in place after loading, so a reload never needs a second crawl. Each stage has
its own decisions file: [decisions/](decisions).

## Stack

Cloudflare Workers (plain JS, no framework) · Cloudflare R2 + Basin Catalog (Iceberg REST) · Basin SQL
(DataFusion dialect) · DuckDB · PyIceberg/pyarrow · Python 3 (`uv`) · curl_cffi for the crawl · Wrangler 4.

## Repo layout

| path | what |
|---|---|
| `worker/` | the MCP server: `src/index.js`, `test.mjs`, `wrangler.toml` |
| `crawler/` | the crawl of data.inaproc.id (`python -m crawler.crawl`) and its uploader to R2 |
| `jev/` | the Jev category and relevance scoring that fills `packages` |
| `loader/` | Parquet and local scores into Iceberg tables |
| `scripts/` | setup, done check, progress and recon scripts |
| `docs/` | every doc: guide, setup, architecture, component notes, decisions |
| `docs/decisions/` | why each component is built the way it is |
| `requirements.txt` | Python dependencies of crawler, jev, loader and scripts |
| `.github/workflows/ci.yml` | CI: worker test, `compileall`, crawler self-check |
