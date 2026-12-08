# Crawler decisions

Why the crawl, its output format and the R2 copy are what they are. From the crawl project's log;
the report-scope and report-layout entries stay in that project. Newest first within each section.

## Access
- The 403 `{"error":"Forbidden."}` was not auth. The page's fetch helper adds `x-request-time` and
  `x-secret = btoa(reverse(time))` (chunk `2jhi3sk-vbaif.js`, function `a`). Sending the same
  headers is exactly what an anonymous browser does.
- Exports are public too. `/export/signature` signs any `{path, body}` for anonymous visitors. The
  UI's "pick an instansi first" rule is client-side only, and the crawler respects it: every export
  job is scoped to one instansi.
- `/realisasi-rup-ppk/{table,summary,export}` return `401 Unauthorized` without login.
  **Not crawled.** It needs an account, which is out of bounds.

## Bulk method
- Export jobs over page-by-page crawling. The table caps `limit` at 100, so the ~110M rows across
  four views would mean more than 1M paged requests. An export job streams about 500 rows/s
  server-side for realisasi, and RUP is faster.
- Small units are paged instead (year or jenis ≤ 50k rows, instansi ≤ 2k rows). The first version
  counted all ~600 instansi per year at 1 req/s, even for 2027 with only 63 rows, which spent 10 minutes
  on empty partitions.
- Concurrency: two processes (realisasi; RUP views), each with 3 concurrent units and a
  1 req/s API pacer. That gives at most 6 export jobs in flight. Backoff starts at 10s, doubles to a
  300s cap, and rotates the identity on 403/429/5xx.
- Parity: each unit is checked against the site's `tableTotalRows` for the same filters. A mismatch
  re-reads the total once (live data moves), retries up to 3 times, then is recorded in
  `manifest.json` under `partitions_with_gap`.
- Raw format: exports arrive as CSV, so raw is the gzipped CSV as served. Paged units are kept as
  gzipped JSONL of the API rows.

## Views
- realisasi-rup: crawled with `section=detail` (one row per RUP). The default `rekap` section is a
  per-instansi aggregate whose table comes back empty. The year summaries are saved in `raw/lookups`.
- RUP: `view_table=Anggaran` (the site default, "paket") and `view_table=Kegiatan`. Their exports
  have identical columns and slightly different row counts (for example 2026: 4,808,732 vs
  4,811,043). Both are kept as served.
- RUP data stays on this machine only. Nothing is uploaded.

## Per-package detail
- The site's routing: `sumber_transaksi` containing "katalog" opens the ekatalog view, which
  has data only for E-Katalog Versi 6.0. Containing "tender" opens detail + jadwal.
  Everything else (E-Katalog 5.0, Pencatatan, Swakelola, Tokodaring, E-Order) has no detail.
- Probes: Tender has detail + jadwal for every sample. E-Katalog 6.0 has ekatalog for every sample.
  Non Tender returned detail for about 1 in 5 samples, which looks like id collisions with tender
  ids, so it is not used.
- Volume: about 301k Tender packages (2 calls each) and about 3.08M E-Katalog 6.0 packages (1 call
  each). At the polite 1 req/s that is about 7 days for Tender and about 36 days for ekatalog.
  **Decision:** fetch a seeded random sample of 2,000 packages per year per kind (all of them for
  2027). The `details` command crawls the full set without `--sample`, resumably, if wanted later.

## Destination
- The owner's 2026-11-19 00:55 update supersedes the earlier local-only note. After the done check,
  the final dataset goes to the owner's R2 bucket `inaproc`, and the local copy stays.

## Disk and output format
- About 41 GB free on `/` at crawl time. Final per-year CSVs are gzip only (`.csv.gz`), and Parquet
  uses zstd. Build streams one view/year in 500k-row chunks: realisasi 2025 (4.9M rows) took 286 s
  at 0.85 GB peak RSS, producing 357 MB csv.gz and 272 MB parquet. Projected total is ~14 GB of
  outputs plus ~6 GB raw.
- Build checks free space before each view/year and stops if the projected free space would fall
  below 10 GB. Each stop is logged here.
- Build needs pyarrow, which the shared fetch venv lacks and must not be changed, so build and upload
  run from the task venv `.venv`.

## realisasi-rup rows without jenis/instansi
- For realisasi-rup (section=detail), the jenis totals sum to less than the year total: 2022 is
  89,605 short, 2023 is 182,430 short, 2024 is 212,191 short, 2025 is 197,121 short, and 2026 is
  169,760 short. 2027 (paged whole) is complete. Every other view/year sums exactly. The jenis sum for realisasi-rup equals the /rup total of the same year to the row
  (for example 2026: 4,808,732), so the extra rows are realisation records without a matching RUP,
  and therefore without instansi or jenis.
- No filter isolates them. `status_rup` without a jenis filter returns HTTP 500 server-side.
  Exports are instansi-scoped (the UI rule), so they cannot reach the rows.
- The one complete route an anonymous browser has is paging the unfiltered table, at about 50k
  requests per year (about 14 h per year at 1 req/s). **Not run.** The gap is recorded in
  manifest.json per year. The realisasi view itself has no such gap.

## Destination and R2 layout (owner, 2026-11-19 03:13 WIB) — supersedes earlier RUP-local and 00:55 layout notes

This supersedes:
- The Views note "RUP data stays on this machine only. Nothing is uploaded."
- The Destination section dated 2026-11-19 00:55, specifically any remaining ambiguity about whether RUP is uploaded, and the earlier example layout (`<view>/<year>/...` in the brief / uploader). The 00:55 decision to upload to bucket `inaproc` and keep the local copy still stands; this update makes the scope and layout exact.

Scope:
- Upload ALL 4 views to the Cloudflare personal-account R2 bucket `inaproc`: realisasi, realisasi-rup, rup, rup-kegiatan, all years 2022–2027.
- Local copies stay. Never delete local files.
- Do not interrupt or restart running exports or builds. Apply this at upload/repack time from the already-built parquet.

R2 layout (Hive-style):
- Parquet (zstd): `view=<view>/tahun=<year>/part-*.parquet`
  View key values: `realisasi`, `realisasi-rup`, `rup`, `rup-kegiatan`.
  (`rup` is the Anggaran/paket view; the uploader previously used `rup-anggaran`.)
- csv.gz under a parallel prefix so query engines can glob the parquet Hive tree cleanly:
  `csv/view=<view>/tahun=<year>/part-*.csv.gz`
  (Chosen over placing csv.gz alongside the parquet parts, which would pollute Hive globs.)
- `manifest.json` at the bucket root.
- Detail tables (from the 00:55 decision) still upload under `details/<year>/...`, not mixed into the view Hive partitions. raw/ remains optional.

Row sort inside each uploaded file:
- Intended order: `nama_instansi`, then `nama_satuan_kerja`, then `kode`.
- Actual columns differ by view, so use the closest available keys (verified on the 2027 builds):
  - all views: `nama_instansi`
  - then `nama_satuan_kerja` if present, else `nama_satker` (RUP Anggaran and RUP Kegiatan have `nama_satker` only)
  - then `kode` if present, else `kode_paket` (realisasi) or `kode_rup` (realisasi-rup, rup, rup-kegiatan)
- Sorting is done at upload/repack time from the built parquet. Do not rebuild mid-crawl, and do not overwrite or delete the original built files; write sorted parts to a temp area (or stream straight to R2) and keep the local originals.
- Mind RAM (~11 GB total) and disk (about 34 GB free as of this note). Use streaming / DuckDB. If DuckDB is used, put it in a separate venv — not the shared fetch venv, and do not change that venv. The task `.venv` already has pyarrow 26.0.1; DuckDB is not installed there.

Constraints:
- Do not modify or touch other buckets or existing Workers.
- Never print secrets.
- Verify object counts/sizes after upload.

## Data quirks kept as served
- realisasi 2023 contains 1 fully identical duplicate row. The site's own total (7,547,844) counts it,
  so it is kept.
- RUP views: export units name the satker column `nama_satuan_kerja`, while paged units
  (2027, and instansi ≤ 500 rows) carry the live JSON's `nama_satker` and `cara_pengadaan_label`.
  Both columns are kept. The sort for the R2 copy coalesces them.
- Some export jobs freeze at the same row count on every retry. The crawler cancels a job with no
  progress for 5 min. A jenis job that fails twice is split into per-instansi jobs, and an instansi
  job that fails falls back to paging. All units ended with rows == expected.
- Uploaded 2026-11-19 with `uploader/repack_upload.py`: 2,158 objects, 9.87 GB. The Hive view
  partitions and their csv twins (24 each) are sorted copies. The local built files are unchanged.
  The earlier flat-layout uploader (`uploader/upload.py`) was superseded by the owner's Hive layout,
  never run, and removed from the repo.

## Per-package detail for relevant packages (owner, 2026-11-19)
- Scope: details for every package at Jev relevance >= 75, on top of the 2,000/year sample. `jev/make_detail_targets.py`
  writes the target list `$INAPROC_JEV/detail_targets_rel75.csv` (source, tahun, kode, sumber). It is Jev-derived, so it stays local.
- `python -m crawler.crawl details --targets <csv>` fetches only the listed packages. Realisasi packages are routed by their own `sumber_transaksi`:
  Tender gets detail + jadwal, E-Katalog 6.0 gets ekatalog, and other sources have no detail page. Kind `rup` fetches RUP detail.
- RUP detail is `GET /rup/detail?kode=<kode_rup>`, the call behind the RUP page's detail panel. The page also sends `kind`
  (Penyedia/Swakelola), but the answer is identical without it. One call returns `main` (jadwal pemilihan penyedia, jadwal
  pelaksanaan kontrak, pemanfaatan barang/jasa, uraian/spesifikasi/volume pekerjaan, metode pemilihan, total pagu), `lokasi`,
  `sumberDana` and `jenisPengadaan`. Tables: `data/details/rup_detail_<year>` and `rup_sumber_dana_<year>`, keyed by `kode_rup`.
  `lokasi` and `jenisPengadaan` stay in the raw JSONL.
- The tender jadwal is the selection schedule and ends at "Penandatanganan Kontrak". Contract duration comes from the RUP's
  `jadwal_pelaksanaan_kontrak_mulai/akhir`, which have month precision ("Maret 2024").
- RUP targets are the relevant RUP packages plus the `kode_rup` of relevant realisasi packages, so realised deals also get a
  contract schedule. Realisasi rows can hold several `kode_rup` separated by ";", and these are split. Each kode is kept once,
  in its earliest year.
- Rate (owner: faster than 1 req/s, one process per year): one `details` process per year, each with a 0.25 s pacer and
  2 workers, so at most 4 req/s and 2 requests in flight per process. The per-year run took about 5 minutes. The logs
  show no 429, 403 or retry.
- Raw detail files are flushed after every record. A kill can leave the last gzip member without its trailer, and gzip cannot read
  past that once another member is appended. Before appending, `seen_kodes` therefore rewrites such a file with its complete records.
- Coverage: Tender 313/313, E-Katalog 6.0 567/567, relevant RUP packages 2,473/2,521, kode_rup from realisasi 664/918.
  `/rup/detail` returns an empty `main` for the other 302, with or without `kind` or `tahun`. Of these, 253 are in no 2022–2027
  RUP file, and 49 are mostly Kegiatan-only RUP rows.
- Raw files and detail tables now hold the random sample and the targeted packages together. Join on `kode_paket`/`kode_rup` to
  select either set.

## Jev package key (owner, 2026-11-19)
- In realisasi, `kode_paket` is unique only together with `sumber_transaksi`. Unrelated packages of different sources share a code.
  One example is 2024 kode 121064, which holds a Rp 862.9 B Non Tender dam construction, a Rp 411 juta Pencatatan accommodation
  package and a Toko Daring plastic-clip order. Jev packages are now keyed by (kode_paket, sumber_transaksi), and realisasi
  Swakelola is dropped to match the RUP rule `cara_pengadaan = Penyedia`. E-Katalog 5.0 orders that contain relevant items are
  split into item units. Details and numbers: [jev.md](jev.md), "Package key".

