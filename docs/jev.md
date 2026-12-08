# Jev scoring

Assigns a category and a 0-100 relevance score to procurement package names, for fit with the company
group profile in `jev/jevlib.py`. Output is what `loader/load_local.py` loads as `inaproc.packages`.
The code is in `jev/`; [decisions/jev.md](decisions/jev.md) records the batch size, the cost and what
the probes showed.

Model: `typesafe/jev-1.14` through the OpenRouter Decisions API, prompt `v2`. Relevance is stored as
`round(jev_score * 25)`, so the 0-4 anchors become 0/25/50/75/100 and everything between is kept.
Scores are cached per normalized name, so a rerun only pays for names it has not seen.

| file | what |
|---|---|
| `jev/jevlib.py` | key loader, category definitions, relevance anchors, company profile, request builder |
| `jev/run.py`, `probe.py`, `probe2.py`, `sample.py` | the 1,000-name test run that settled batch size and prompt shape |
| `jev/full/build_filter.py` | filters realisasi + RUP 2022-2027 into candidate packages and unique names |
| `jev/full/score.py` | scores names in batches, resumable from `answers.jsonl`, logs `cost.jsonl` |
| `jev/full/jevlib_v2.py` | prompt v2 (compact state, one choice and one score question per item) |
| `jev/full/make_outputs.py` | packages_scored.parquet, name_scores.parquet, top_relevant.csv, summary |
| `jev/full/make_detail_targets.py` | `detail_targets_rel75.csv` for `crawler/crawl.py details --targets` |
| `jev/full/compare.py` | compares scoring runs |

## Run

```bash
uv venv .venv && uv pip install duckdb pyarrow pandas
export OPENROUTER_ENV=~/.config/openrouter/env        # file holding OPENROUTER_API_KEY=...
export INAPROC_PROJECT=~/handoffs/inaproc-realisasi    # holds data/ and jev/
export INAPROC_DATA=$INAPROC_PROJECT/data

cd jev/full
python build_filter.py          # candidates + names.csv
python score.py                 # batches, resumable, logs cost.jsonl + answers.jsonl
python make_outputs.py          # packages_scored.parquet, name_scores.parquet
python make_detail_targets.py 75
```

`score.py` writes next to itself (`jev/full/`). The scoring costs money per call, so read
[decisions/jev.md](decisions/jev.md) for the cost of the last full run before starting another.

## Data contract

`packages_scored.parquet` columns, as `loader/load_local.py` expects them:
`source, tahun, kode, sumber, unit, kode_rup, nama_paket, instansi, satker, value, order_value,
jenis_pengadaan, metode_pengadaan, rup_view, norm, category, relevance, cat_conf`.

Keys: `(source, tahun, kode)` with `source` in `rup`/`realisasi`; `kode` is `kode_rup` for RUP and
`kode_paket` for realisasi, which is only unique together with `sumber` (`sumber_transaksi`).
