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
- Machine paths and the shebangs' venv paths became env vars, at first with the old machine paths as
  defaults (`INAPROC_PROJECT`, `INAPROC_MCP` and friends). The code cleanup below replaced those.
- `crawler/status.py` printed hardcoded proxy tails; the column now takes `INAPROC_PROXY_LABEL`.

## Code cleanup

- One Jev pipeline: `jev/full/` moved up to `jev/`, `jevlib_v2.py` became `jev/jevlib.py`, and the
  1,000-name test scripts, the v1 lib and `compare.py` were removed. They are in git history.
- `crawler/crawl.py` became one module per subcommand, run as `python -m crawler.crawl` from the repo
  root, with the same subcommands and options. `crawler/uploader/upload.py` (never run) was removed.
- Generated `filter_stats*.json` files left git; nothing reads them.
- Every default path is relative to the repo root: data in `./data`, the Jev work dir in `./data/jev`
  (`INAPROC_JEV`), report lists in `./data/report` (`INAPROC_REPORT`), token files at the root.
  `INAPROC_PROJECT` and `INAPROC_MCP` are gone. A machine whose files live elsewhere sets them in `.env`.
- `requirements.txt` lists the Python dependencies, and `.github/workflows/ci.yml` runs the worker
  test, `compileall` and the crawler self-check on every push.
