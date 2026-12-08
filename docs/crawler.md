# Crawler

Downloads the public data behind https://data.inaproc.id — `realisasi`, `realisasi-rup` and `rup` in both
the Anggaran and Kegiatan views, 2022-2027 — plus the per-package detail pages. It does what an anonymous
browser does, with no login.

The code is in `crawler/`. Its output is what `loader/load.py` turns into Iceberg tables.
[decisions/crawler.md](decisions/crawler.md) records why the partitioning, proxy and detail rules are
what they are.

## Files

Paths are from the repo root.

| file | what |
|---|---|
| `crawler/crawl.py` | CLI entry point: `python -m crawler.crawl lookups|exports|details|build|verify` |
| `crawler/common.py` | data paths, the four views, JSON helpers, the per-thread API client |
| `crawler/lookups.py` | `lookups`: filters, instansi lists, summaries |
| `crawler/exports.py` | `exports`: partition plan, paging or export job per unit, reading units back |
| `crawler/details.py` | `details`: detail/jadwal/ekatalog/RUP pages, `--targets` routing, raw-file repair |
| `crawler/build.py` | `build`: streamed Parquet + CSV per view/year, detail tables, `manifest.json` |
| `crawler/verify.py` | `verify`: spot-check saved rows against the live table |
| `crawler/inaproc.py` | client for the site's dashboard API: signing, paging, export jobs, GCS download |
| `crawler/proxy.py` | proxy pool from `INAPROC_PROXIES`; empty means direct |
| `crawler/status.py` | progress per view/year from `plan.json` + `.meta.json` |
| `crawler/done_check.py` | every built file opens, row counts match `manifest.json` |
| `crawler/test_details.py` | self-check for `--targets` routing, raw-file repair, RUP detail tables |
| `crawler/fixtures/` | one captured RUP detail response, used by the test |
| `crawler/uploader/r2.py` | S3 client for R2 from a Cloudflare API token (derives the keys, never prints them) |
| `crawler/uploader/repack_upload.py` | upload into the Hive layout the loader reads, sorted, with DuckDB |

## Setup

```bash
cd crawler && uv venv .venv && uv pip install pandas pyarrow numpy curl_cffi python-dotenv boto3 duckdb
```

`build` needs pyarrow; `uploader/repack_upload.py` needs duckdb. One venv with both is enough.

## Configuration

| env | default | what |
|---|---|---|
| `INAPROC_DATA` | `<repo>/data` | output dir: `rup/`, `realisasi_<year>.parquet`, `details/`, `raw/`, `manifest.json` |
| `INAPROC_PROXIES` | empty | one or more proxy URLs, comma or newline separated |
| `INAPROC_PROXY_LABEL` | `-` | display label for the proxy column in `status.py` |
| `INAPROC_CF_TOKEN_FILE` | `~/handoffs/belajar-web/context/cf_api_token` | Cloudflare API token for the R2 upload |
| `R2_BUCKET` | `inaproc` | bucket to upload to |

Cloudflare blocks many datacenter IPs. The crawl in this pipeline ran through residential proxies, one
pool entry per host, addressed by the tail of the hostname (`--proxy 1.24`) so the URL never reaches a
log line. With `INAPROC_PROXIES` unset it connects directly, which may be blocked.

## Commands

Run from the repo root.

```sh
python -m crawler.crawl lookups                     # filters, instansi lists, summaries -> data/raw/lookups
python -m crawler.crawl exports --views realisasi   # the main table; also: realisasi-rup rup rup-kegiatan
python -m crawler.crawl details --kinds tender ekatalog --sample 2000   # per-package detail, see decisions/crawler.md
python -m crawler.crawl build                       # streams parquet (zstd) + csv.gz + data/manifest.json
python -m crawler.crawl verify --n 5                # spot-check random saved rows against the live site
python -m crawler.test_details                      # routing and parsing self-check (offline)
python crawler/done_check.py                        # built files open, counts match the manifest
python crawler/status.py                            # progress table; scripts/progress.sh for a live view
```

- Resume: rerun the same command. A unit whose `.meta.json` has `rows == expected` was skipped.
- Refresh one year: `python -m crawler.crawl lookups --years 2026 && python -m crawler.crawl exports --years 2026 --refresh && python -m crawler.crawl build --years 2026`.
- Options: `--workers` (concurrent units, default 3), `--interval` (global minimum seconds between API calls, default 1.0), `--split jenis|instansi`, `--targets CSV`, `--sample N`, `--details-only`, `--seed`.

## How the site is reached

- Every `/dashboard-api/*` call needs `x-request-time: <ms>` and `x-secret: base64(reverse(x-request-time))`.
  Without them the API answers `403 {"error":"Forbidden."}`. `curl_cffi` impersonates `chrome`,
  `safari18_0` or `chrome131` and rotates the identity on 403/429/5xx.
- Bulk export: `POST /dashboard-api/export/signature {path, body}` returns `x-auth-*` headers;
  `POST <view>/export` with them starts a job; `GET /dashboard-api/export/<id>/events` is an SSE stream
  (the load balancer resets it about every 5 minutes, so the crawler reconnects) that ends with a GCS
  signed URL. The GCS download is direct and does not go through the proxy.

## Partitioning

Per (view, year), the crawler counts top-down with the table endpoint's `tableTotalRows`:

- year ≤ 50,000 rows: page the table (cursor, 100 rows/request)
- else per jenis instansi: ≤ 50,000 rows → page it
- else per instansi: ≤ 500 rows → page it; larger → one async export job

Each unit is saved as `data/raw/exports/<view>/<year>/<jenis>_<instansi>.{csv.gz|jsonl.gz}`, with a
`.meta.json` recording expected vs saved rows, the filters, the job id and timestamps. `plan.json` lists
the units of the latest plan; `build` reads only those.

## Output

| path | content |
|---|---|
| `data/realisasi_<year>.{parquet,csv.gz}` | one row per package |
| `data/realisasi_rup_<year>.{parquet,csv.gz}` | realisasi-rup detail section, one row per RUP |
| `data/rup/rup_anggaran_<year>.{parquet,csv.gz}` | `/rup` default view |
| `data/rup/rup_kegiatan_<year>.{parquet,csv.gz}` | `/rup?view_table=Kegiatan` |
| `data/details/*_<year>.{parquet,csv.gz}` | tender detail + jadwal, ekatalog pesanan/barang/rup, RUP detail |
| `data/raw/` | raw export CSVs, paged JSON, detail JSONL, lookups |
| `data/manifest.json` | per year/view: site total, saved rows, gaps, timestamps |

Rows are kept as served, including the one exact duplicate in realisasi 2023 and the years whose column
sets differ. The build streams one view/year at a time (peak ~1 GB RAM), checks free disk before each,
and stops below 10 GB free.

## R2 copy

`uploader/repack_upload.py` re-sorts each file (instansi, satker, then `kode_paket`/`kode_rup`) and
streams it to the bucket with DuckDB, so the local Parquet is only read:

| key | content |
|---|---|
| `view=<view>/tahun=<year>/part-0.parquet` | zstd parquet, view in `realisasi`, `realisasi-rup`, `rup`, `rup-kegiatan` |
| `csv/view=<view>/tahun=<year>/part-0.csv.gz` | same rows, gzip CSV |
| `details/<year>/…` | detail tables |
| `raw/…` | raw crawl dumps |
| `manifest.json` | counts and gaps |

```sh
python crawler/uploader/repack_upload.py [--no-raw]
```

Existing keys are skipped, and row counts are verified after upload. That Hive layout is what
`loader/load.py` reads. Example: `SELECT * FROM read_parquet('s3://inaproc/view=rup/tahun=*/*.parquet', hive_partitioning=true)`.

## Politeness

One request per second by default (`--interval`), 3 concurrent units, identity rotation on blocks with a
backoff the pacer applies globally. Long runs belong in a background terminal with a log file; the crawl
resumes from `.meta.json`, so a kill costs at most the current unit.
