# inaproc-mcp decisions

## Phase 1: local DuckDB plan, abandoned (2026-11-19)

The first design was a DuckDB MCP server on a small box, started during recon and dropped before
anything ran. Kept here because the rejected options still come up.

### Started or registered (nothing to clean up)
- No services, systemd units, tunnels, or cloudflared processes.
- No MCP config written for pi (`~/.pi/agent/mcp.json`), Hermes (`~/.hermes/config.yaml`), or Claude Code.
- No credential or token files created. No bucket objects touched.

### Side effects on disk (harmless, left in place)
- uv cache: `uvx mcp-server-motherduck` downloaded into `~/.cache/uv` (ran `--help` only).
- Test files: `/tmp/ro.duckdb` and `/tmp/ro_copy.csv` from a DuckDB read-only probe.

### Findings for when the task resumes
- A read-only R2 token can't be created automatically. The existing Cloudflare API token on the build machine (used by the crawler's uploader) gets 9109 Unauthorized on `/user/tokens*` and `/accounts/<id>/tokens*`. The owner has to create a read-only token scoped to bucket `inaproc` in the dashboard. Until then the only creds available are the upload creds, and they can write.
- DuckDB 1.5.6 `read_only=True` doesn't block `COPY ... TO` (tested). Read-only mode alone can't protect the bucket. Plan: a small Python MCP wrapper that accepts only `SELECT`/`EXPLAIN` statements, checked by type with `duckdb.extract_statements`. After init it sets `allowed_directories` to the R2 view prefixes and the jev dir, then `enable_external_access=false` and `lock_configuration=true`. Each result returns at most 5,000 rows, and queries time out via `conn.interrupt()`.
- `mcp-server-motherduck` has no bearer auth, so a public endpoint needs a wrapper anyway. Plan: one script with two transports, streamable HTTP plus bearer middleware for remote clients and stdio for local agents.
- Public hostname: the personal CF account has no zones, no tunnels, and Workers subdomain `pwguler.workers.dev`. A named tunnel with a stable hostname needs a zone. Without one, the options are: (a) the owner adds or points a domain, (b) a Worker at `inaproc-mcp.pwguler.workers.dev` proxies to a cloudflared quick tunnel whose URL gets refreshed on start, or (c) a different CF account that has a zone. Tailscale and ngrok aren't installed. This needs the owner's decision.
- Agents on kognos: pi supports MCP (`pi mcp add`, `~/.pi/agent/mcp.json`). Hermes supports MCP (`hermes mcp add`). The Claude Code CLI isn't installed (no `claude` binary, no `~/.claude.json`).

## Phase 2: fully on Cloudflare (2026-11-19)

The earlier kognos-server and tunnel plan is dropped. Nothing from it was ever started.

### Basin SQL and Basin Catalog
Sources: developers.cloudflare.com/basin-sql/* and /basin-catalog/*, fetched 2026-11-19. Pages were last updated 2026-10.
- **Engine.** Basin SQL is a serverless, read-only query engine over Iceberg tables in Basin Catalog (formerly R2 Data Catalog). It reads only Parquet data files.
- **SQL supported.** SELECT/WHERE/GROUP BY/HAVING/ORDER BY, CTEs, all JOIN types, subqueries, window functions (inline OVER only), QUALIFY, UNION/INTERSECT/EXCEPT, GROUPING SETS/ROLLUP/CUBE, exact and approx aggregates, and EXPLAIN, SHOW, DESCRIBE.
- **SQL not supported.** Writes and DDL are rejected with "only read-only queries are allowed". Also unsupported: UNNEST/PIVOT, named WINDOW, LATERAL, `* EXCLUDE`, parenthesized joins, PERCENTILE_DISC, and NOT IN on nullable columns.
- **Limits.** `LIMIT` must be at most 10,000. Heavy queries (multi-way joins, DISTINCT aggregates, big sorts) can time out or be rejected up front by budget-gating.
- **Access.** Wrangler (`wrangler basin sql query <warehouse> "<sql>"`) or REST: `POST https://api.sql.cloudflarestorage.com/api/v1/accounts/<acct>/basin-sql/query/<bucket>`, body `{"query": ...}`, Bearer = a Cloudflare API token with Basin SQL read, Basin Catalog read, and R2 read.
- **Catalog setup.** `wrangler basin catalog enable <bucket>` gives the catalog URI and warehouse. Tables are created and written with PyIceberg, Spark, or DuckDB 1.4+. Non-default jurisdictions aren't supported.
- **Registering existing Parquet.** The Cloudflare docs don't describe registering existing files. PyIceberg `add_files` can, but our files disagree on schema: rup and rup-kegiatan 2027 use `nama_satker` and add `cara_pengadaan_label`, rup-kegiatan 2024 carries both satker columns, and realisasi-rup column order changes between years.

### Decision: rewrite into Iceberg instead of add_files
- One Iceberg table per view, in namespace `inaproc`: `rup`, `rup_kegiatan`, `realisasi`, `realisasi_rup`.
- Each table is partitioned by identity(`tahun`).
- The load adds `satker = coalesce(nama_satuan_kerja, nama_satker)`, keeps the source columns, and drops the constant `view` column.
- It streams from the existing `view=*/tahun=*/part-0.parquet` with DuckDB into PyIceberg `append`. The original objects are read only. Iceberg data lands under the catalog's own table prefix, separate from `view=`.
- Why: a single clean `satker` column, a single schema, and no reliance on name-mapping edge cases in Basin SQL. The price is about 2 GB of extra storage, roughly $0.03/month (below).
- The duplicate row in realisasi 2023 is kept, matching the source. Documented in the README.

### Expected monthly cost (bucket is about 10 GB)
| Item | Usage/month | Included | Cost |
|---|---|---|---|
| R2 storage | about 9.9 GB today + about 2.0 GB Iceberg copy = about 11.9 GB | 10 GB | about 1.9 GB x $0.015 = **$0.03** |
| Basin SQL scanned | assume 1,000 queries x about 50 MB (10 MB minimum each) = 50 GB | 10 GB | 40 GB x $0.0025 = **$0.10** |
| Basin Catalog ops | well under 1M (table loads per query) | 1M | $0 |
| Compaction | off (files are already large) | n/a | $0 |
| R2 Class B reads | under 1M | 10M | $0 |
| Workers (MCP) | under 100k req/day | Free plan | $0 |
| **Total** | | | **about $0.03-$0.15/month**. Even 10x the queries stays under $1.50. |

The brief's pause threshold ("more than ~/month") has no amount in it. Cents per month is under any reasonable threshold, so this proceeds.

### What is built
- Worker `inaproc-mcp` is deployed on the personal account at https://inaproc-mcp.pwguler.workers.dev/mcp. It was deployed with an existing token that has Workers write access. No other Worker was touched.
- It's a plain stateless MCP JSON-RPC server with no agents SDK and no Durable Objects. It needs no session state, so it has nothing to pay for or keep in sync. Tools: query_sql, list_tables, describe_table.
- Guards: one statement per call, which must be SELECT/WITH/EXPLAIN/SHOW/DESCRIBE. `LIMIT 5001` is appended when the query has no LIMIT, and results are truncated to 5,000 rows. Basin SQL also enforces read-only and LIMIT <= 10000. There's no explicit timeout: Basin SQL applies its own, and the Worker waits on a single fetch.
- Bearer token: `token` at the repo root (chmod 600, git-ignored) and Worker secret `MCP_TOKEN`. Requests without a token or with a wrong one get HTTP 401 (verified live).
- `loader/load.py` is the Iceberg loader. Its DuckDB side is verified against R2: per-year projection, `satker` coalesce, row counts. The PyIceberg side has never run, because there is no catalog access yet.

### Blocker: no token with Basin permissions (2026-11-19)
- The only Cloudflare credential on the build machine is the Workers-scoped API token. It returns 403 (code 10000) on `/accounts/<id>/r2-catalog*`, so `wrangler basin catalog get/enable` fails. It also can't create tokens (9109 on `/user/tokens*` and `/accounts/<id>/tokens*`). No wrangler OAuth login exists (`~/.config/.wrangler` has no config).
- The catalog can't be enabled and the tables can't be loaded, and the Worker has no `BASIN_TOKEN`. query_sql currently answers `Basin SQL error: 80011: Unauthenticated.`
- **Needed from the owner:** create the two tokens described in README "Setup", save them as `catalog_token` and `basin_token` at the repo root (git-ignored, chmod 600), then run `scripts/finish.sh`. That script enables the catalog, loads the 4 tables, sets `BASIN_TOKEN`, and runs `scripts/donecheck.sh`.
- The DuckDB-wasm/hyparquet fallback was rejected. DuckDB-wasm is larger than the Worker script size limit. hyparquet gives no SQL engine, and a single year file (up to about 300 MB) doesn't fit in 128 MB of Worker memory for general queries. The blocker is credentials, not an R2 SQL capability gap.
- 2026-11-19 08:20: loader fix, count query uses fetchall() so DuckDB has no unfinished result before streaming (ResourceInUseException).
- 2026-11-19 08:27: Basin Catalog rate-limited per-batch commits (TooManyRequests). Loader now writes one transaction per tahun (1M-row parts), replacing a partial tahun atomically.
- 2026-11-19 08:48: Added derived tables via loader/load_local.py: packages (Jev, partitioned by tahun) and 7 packagedetails_* tables (rup, rup_sumber_dana, tender, tender_jadwal, ekatalog_barang, ekatalog_pesanan, ekatalog_rup), owner-approved names.

- 2026-11-19: GUIDE.md expanded with a data overview, column dictionary (from live DESCRIBE/SELECT), verified join rates, a mermaid ER diagram, 12 tested example queries, and Basin SQL dialect limits found in live tests.
- 2026-11-19 14:47 WIB: re-ran load_local.py after the list-detail fetch; packagedetails_rup 3243->4557, rup_sumber_dana 4189->5704, others unchanged. Pemda/KL list scoring not loaded yet.
- 2026-11-19 15:00 WIB: added pemda/K/L Jev scores at Rp 100-500 juta to inaproc.packages. Built derived/packages_extra.parquet (965,142 RUP rows not already in packages_scored). Scores come from jev/full/name_cache.jsonl, same prompt v2 and model as the original run; relevance is already round(jev_score * 25) on a 0-100 scale, same nine category labels, no conversion. load_local.py now unions packages_scored (score_batch full_500jt, 645,767) with packages_extra (pemda_100jt 692,610, kl_100jt 272,532). 75 packages in both candidate lists were tagged pemda_100jt. sumber, unit and order_value are null on the new rows (same as other RUP rows); rup_view was reconstructed from the Anggaran vs Kegiatan exports. Table is now 1,610,909 rows. MCP verified: no extra key dups, no overlap with full_500jt, RUP keys unique. Worker description, GUIDE.md and README.md were updated.

## Crawler and Jev scoring in the repo (2026-12-06)

The crawl project folder was deleted on 2026-11-26 after its code and reports went to the R2 bucket under
`code/`. The crawl and the scoring code were restored to this repo from there:

- `crawler/` = `code/crawler/` (crawl.py, inaproc.py, status.py, done_check.py, test_details.py) plus
  `code/uploader/` (r2.py, upload.py, repack_upload.py), `code/progress.sh` -> `scripts/progress.sh`, and
  one captured detail response as `crawler/fixtures/rup_detail_probe.json` for `test_details.py`.
- `crawler/decisions.md` is the crawl-related part of `code/decisions.md`; the report-scope and
  report-layout entries stay in that project.
- `jev/` = the scoring code from `code/jev/` (jevlib, the 1,000-name probes, and `full/`: filter, score,
  outputs, detail targets, compare) with its own README and decisions.

Left out on purpose: everything under `code/report/` (the deliverable report, its PDFs, HTML, fonts,
candidate parquet, `names_to_score.csv`, `ide-usulan*`), all data parquet and jsonl, `code/logs/`,
`code/watch.log`, `code/recon/` probe scripts, `code/DESIGN.md`, `brief.md`, `*.bak-*` snapshots, and the
Jev summaries and validation reports (they carry report findings).

Changes made while importing, none behavioural:

- The crawl read its proxies from another local project (`sys.path` into that project, plus its `.env`). Replaced by `crawler/proxy.py` and `INAPROC_PROXIES`, so the crawler has no dependency outside
  this repo and no proxy URL in code. `--proxy <host tail>` still works, over the env pool.
- Machine paths and the shebangs' venv paths became env vars with the old values as defaults:
  `INAPROC_DATA`, `INAPROC_PROJECT`, `INAPROC_MCP`, `INAPROC_CF_TOKEN_FILE`, `OPENROUTER_ENV`, `R2_BUCKET`.
  `INAPROC_DATA` now means the data dir itself, `INAPROC_PROJECT` the root that holds it, `jev/` and
  `report/`, which removes the ambiguity between the crawler and the loaders.
- `crawler/status.py` printed hardcoded proxy tails; the column now takes `INAPROC_PROXY_LABEL`.
