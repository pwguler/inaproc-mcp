# Repository history

How this repo got its shape, and what it deliberately leaves out. The other files in this folder record per-component decisions.

The crawl project folder was deleted on 2026-11-26 after its code and reports went to the R2 bucket under
`code/`. The crawl and the scoring code were restored to this repo from there:

- `crawler/` = `code/crawler/` (crawl.py, inaproc.py, status.py, done_check.py, test_details.py) plus
  `code/uploader/` (r2.py, upload.py, repack_upload.py), `code/progress.sh` -> `scripts/progress.sh`, and
  one captured detail response as `crawler/fixtures/rup_detail_probe.json` for `test_details.py`.
- `docs/decisions/crawler.md` is the crawl-related part of `code/decisions.md`; the report-scope and
  report-layout entries stay in that project.
- `jev/` = the scoring code from `code/jev/` (jevlib, the 1,000-name probes, and `full/`: filter, score,
  outputs, detail targets, compare) documented in `docs/jev.md` and `docs/decisions/jev.md`.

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
