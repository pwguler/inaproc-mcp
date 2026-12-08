# Jev scoring

Assigns a category and a 0-100 relevance score to procurement package names, for fit with the company
group profile in `jev/jevlib.py`. Output is what `loader/load_local.py` loads as `inaproc.packages`.
The code is in `jev/`; [decisions/jev.md](decisions/jev.md) records the batch size, the cost and what
the 1,000-name test showed.

Model: `typesafe/jev-1.14` through the OpenRouter Decisions API, prompt `v2`. Relevance is stored as
`round(jev_score * 25)`, so the 0-4 anchors become 0/25/50/75/100 and everything between is kept.
Scores are cached per normalized name, so a rerun only pays for names it has not seen.

| file | what |
|---|---|
| `jev/jevlib.py` | key loader, company profile, prompt v2 (categories, relevance anchors, rules), request builder, batching |
| `jev/build_filter.py` | filters realisasi + RUP 2022-2027 into candidate packages, unique names and `filter_stats.json` |
| `jev/score.py` | scores names in batches, resumable from `name_cache.jsonl`, logs `cost.jsonl` |
| `jev/make_outputs.py` | packages_scored.parquet, name_scores.parquet, top_relevant.csv, summary_data.md |
| `jev/make_detail_targets.py` | `detail_targets_rel75.csv` for `python -m crawler.crawl details --targets` |

## Run

From the repo root:

```bash
export OPENROUTER_ENV=~/.config/openrouter/env   # file holding OPENROUTER_API_KEY=...
export INAPROC_DATA=./data                       # the crawl output
export INAPROC_JEV=./data/jev                    # Jev work dir: inputs, cache and outputs

python jev/build_filter.py          # candidates + names.csv
python jev/score.py                 # batches, resumable, logs cost.jsonl, caches name_cache.jsonl
python jev/make_outputs.py          # packages_scored.parquet, name_scores.parquet
python jev/make_detail_targets.py 75
```

Every file is read from and written to `$INAPROC_JEV`. The scoring costs money per call, so read
[decisions/jev.md](decisions/jev.md) for the cost of the last full run before starting another.

## Data contract

`packages_scored.parquet` columns, as `loader/load_local.py` expects them:
`source, tahun, kode, sumber, unit, kode_rup, nama_paket, instansi, satker, value, order_value,
jenis_pengadaan, metode_pengadaan, rup_view, norm, category, relevance, cat_conf`.

Keys: `(source, tahun, kode)` with `source` in `rup`/`realisasi`; `kode` is `kode_rup` for RUP and
`kode_paket` for realisasi, which is only unique together with `sumber` (`sumber_transaksi`).
