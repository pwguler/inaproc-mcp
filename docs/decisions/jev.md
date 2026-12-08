# Jev scoring decisions

Why the scoring is shaped this way: the 1,000-name test that settled batch size and prompt, then the full 2022-2027 run.

## 1,000-name test

The test's scripts (`sample.py`, `run.py`, `probe*.py`, the v1 `jevlib.py`) are in git history before the code cleanup; `jev/` holds only the full-run pipeline.

- RUP source is `data/rup/rup_anggaran_2025.parquet`; `data/rup_2025.parquet` does not exist.
- Filtering runs in pyarrow (project `.venv`), streaming 500k-row batches with only the needed columns, under `nice -n 15`. Peak RSS 2.6 GB, 37 s. DuckDB was not needed.
- Package value is the sum of `total_nilai` over every row of the package (realisasi: per `kode_paket`), including rows that the keyword or column filters drop. A package passes when at least one of its rows passes the filters and its value is ≥ Rp 500 juta.
- The non-tech keyword list is the one in `/tmp/fcount.py`, used as is. It also drops some tech names through substrings (`transport` in "sistem transportasi cerdas", `rapat` in "rapat online"). That is accepted for a test; review the list before the full run.
- Deduping uses lowercase, whitespace-collapsed `nama_paket`. Per name, the package with the largest value supplies instansi and value.
- Sample: 75 tech-keyword names plus 425 random names per source, seed 42, unique across sources. `sample.py` was fixed to keep drawing tech names until 75 are new; the first draw produced 999 rows because one RUP tech name was already chosen from realisasi. The old file is kept as `sample1000.csv.v1`.
- The tech regex matches `jaringan`, so irrigation networks (`jaringan irigasi`) enter the tech pick. Jev classifies them as Others, so the effect is limited to a smaller real tech share in the tech pick.
- Request design (`build_compact` in the v1 `jevlib.py`; v2 keeps its shape as `build`): category definitions, relevance levels and the company profile go in `state` once. Each item gets a `choice` question with short labels and a `score` question with five short levels. Criteria are billed for every question, so the first design (full definitions in each question) cost about 2x more per item at the same batch size.
- Batch size 30 items (60 questions) per call, with a cap of 31,000 request bytes. Above about 32,000 bytes Jev switches to long-context mode, which TypeSafe documents as slower and less accurate. The last batch has 10 items.
- On a 60-item probe, compact batch 30 agreed with single-item calls (full definitions) on 57/60 categories, with mean relevance difference 7 points, at one third of the tokens per item.
- Relevance: Jev's score question returns a weighted position on the 0–4 scale. The CSV stores `round(score * 25)` as 0–100.
- 4 concurrent workers. Every call is logged to `cost.jsonl`, raw answers to `answers.jsonl`; `run.py` resumes from `answers.jsonl`.
- `test1000.csv` has the six requested columns plus `cat_conf` (choice confidence) and `pick` (tech or random) at the end.

## Full run 2022-2027

### Filter v2 (`jev/build_filter.py`, DuckDB, nice 10, memory_limit 3 GB; 87 s, 2.0 GB peak RSS)
- Sources: realisasi = `data/realisasi_<year>.parquet`; RUP = `data/rup/rup_anggaran_<year>.parquet` plus rows of `data/rup/rup_kegiatan_<year>.parquet` whose `kode_rup` is not in Anggaran (Kegiatan is an alternate view of the same packages; 2025 adds 4,195, 2022 adds 27,157). `realisasi_rup_<year>` is not used: it is one row per RUP with the same keys as Anggaran and has no `cara_pengadaan`, so it would double count RUP.
- Satker: `coalesce(nama_satuan_kerja, nama_satker)` per file (Anggaran 2027 and Kegiatan 2027 have only `nama_satker`; Kegiatan 2024 has both).
- Year = the file's year. A realisasi package is (`kode_paket`, `sumber_transaksi`) (see Package key). Its value is the sum of `total_nilai` over its rows, and it passes if any row passes. RUP uses `total_nilai` per `kode_rup`. Minimum Rp 500 juta. Drop `jenis_pengadaan` containing Konstruksi, `metode_pengadaan` Dikecualikan, realisasi `metode_pengadaan` Swakelola, RUP `cara_pengadaan` other than Penyedia.
- Final non-tech drop list (the `/tmp/fcount.py` list minus `transport` and `rapat`):
  `perjalanan dinas, \batk\b, alat tulis, makan, minum, konsumsi, \bobat\b, \btab\b, \bmg\b, kapsul, sirup, injeksi, honor, \bbbm\b, bahan bakar, listrik, sewa gedung, seragam, pakaian, langganan air, \bpdam\b, kertas, tinta, toner, snack, catering, katering, perjalanan, uang saku, belanja pegawai, gaji, tunjangan, pemeliharaan gedung, kebersihan, cleaning, alat kesehatan, bahan medis, reagen, beras, sembako, pupuk, benih, bibit, semen, pasir, aspal`
- Tech override: a name matching the drop list is kept when it also matches
  `aplikasi, sistem, software, perangkat lunak, \bdata\b, digital, \btik\b, \bict\b, server, jaringan, cctv, kamera, drone, siber, cyber, intelijen, monitoring, media sosial, sosial media, \bai\b, artificial intelligence, kecerdasan, analitik, analytic, dashboard, website, lisensi, license`
  (the brief's list plus English and Indonesian synonyms). The override rescues 6k–39k rows per year/source (`filter_stats.json`, written by `build_filter.py`). `sistem` and `jaringan` are broad, so some non-tech names (water systems, irrigation networks) now reach Jev; Jev puts them in Others and the cost is small.
- Dropping `rapat` sends plain meeting packages ("Rapat Koordinasi ...", full-board meeting packages) to Jev; they land in Others.
- Dedupe key: `lower(trim(regexp_replace(nama_paket, '\s+', ' ')))` across all years and both sources. Per name, the largest package supplies the name and instansi sent to Jev. `packages_filtered.parquet` is the name → packages mapping (source, tahun, kode, sumber, unit, kode_rup, instansi, satker, value, order_value, jenis, metode, rup_view).
- 2025 check against the test: realisasi 74,576 packages pass (test 73,826), 52,446 unique names (test 51,715); the difference is the removed keywords and the override.
- Totals: 645,767 units and 330,801 unique names (realisasi 152,787, RUP 238,582, across all years). The first full build had 669,472 packages and 367,921 names under the kode_paket-only key.

### Jev v2
- Instructions in `jev/jevlib.py`: a `rules` block in `state` (buyer does not raise relevance; ads/publications/printing/billboards/events are Others; medical devices are Others; generic electrical/building equipment is Others; social media account management and content production stay buzzer) plus matching exclusion notes in the category definitions. Same 9 categories, same company profile, same 0–4 score scale mapped ×25.
- Two validation rounds on the 1,000 test names (`jev/full/validation.md`, not in this repo). Round 1 over-corrected social media content editing to Others; round 2 fixed it. Round 2 is final.
- Cost estimate before the full run: $0.01577 per 1,000 names × 367,921 = $5.80, under the $25 budget.
- Full run: 30 names per call, under 31,000 bytes, 8 workers, retries with exponential backoff (up to 8 tries, 60 s cap) on 408/429/5xx and network errors. Each scored name is appended to `name_cache.jsonl` in the Jev work dir (`$INAPROC_JEV`) keyed by the normalized name, with model, prompt version and timestamp; re-running `score.py` only scores names not in the cache, so a crash or a monthly refresh pays only for new names. `name_scores.parquet` is built from the cache.
- Full run result: 13,188 calls, 0 retries, 0 failed batches, $5.816266806, 877 s wall. Coverage 100% of 367,921 names.
- Outputs (`jev/make_outputs.py`): `packages_scored.parquet` joins every filtered package to its name score. `top_relevant.csv` holds packages at relevance ≥ 50. Detail-fetch counts are per (year, kode), split by source. In `summary.md`, the top 20 instansi are ranked by realisasi value at relevance ≥ 50, with RUP value shown next to it, because adding plan and transaction would double count. The top 30 packages are those at relevance ≥ 75, ranked by value; sorting by relevance first would fill the list with small 95–100 names.
- `summary_data.md` (in `$INAPROC_JEV`) is the generated data part of `summary.md`; `make_outputs.py` rewrites it on each run.

### Package key (owner, 2026-11-19)
- `kode_paket` repeats across `sumber_transaksi` for unrelated packages (Tender, Non Tender, E-Katalog 5.0, Pencatatan, Toko Daring).
  The first full build grouped realisasi by `kode_paket` alone. It summed unrelated packages under one name and never scored the
  other names. For example, 2024 kode 121064 is a Rp 862.9 B Non Tender dam construction, a Rp 411 juta Pencatatan accommodation
  package and a Toko Daring plastic-clip order.
- A realisasi package is now (`kode_paket`, `sumber_transaksi`). In 2025 every source has exactly one row per package, except
  E-Katalog 5.0. Its rows are the items of one order: 4.0 rows per order on average, and 266,752 of 574,375 orders have more than
  one item name.
- Realisasi `metode_pengadaan` Swakelola (= sumber Pencatatan Swakelola) is dropped, matching the RUP rule `cara_pengadaan = Penyedia`.
- E-Katalog 5.0 (owner: keep order level, only relevant items matter, no scoring for ATK and similar items): an order that
  holds an item whose name already scored >= 50 is split into item units, one per distinct item name, valued at that item's rows.
  Its other items then do not count as relevant spend. Every other order stays one unit, named by its largest item that has a
  score, or else its largest item. 2,521 orders are split (2022: 336, 2023: 763, 2024: 1,157, 2025: 265).
  `packages_filtered.parquet` and `packages_scored.parquet` carry `sumber`, `unit` (package or item) and `order_value` (the
  order total for an item, the package value otherwise).
- Item-level scoring of every E-Katalog 5.0 order was costed and not taken: 672k new names, about $10.6. Scoring only items of
  Rp 10 juta or more would have been 357k names, about $5.6.
- Effect: realisasi packages >= Rp 500 juta fell from 313,975 to 271,802 (290,239 units). 42,281 old packages no longer
  exist, holding Rp 184.1 T of old summed value. Of these, 24,262 were merges of different sources whose parts each fall below
  Rp 500 juta or fail the filter, 7,725 were Swakelola, and 10,294 lost a Swakelola part.
- Rescore: 12,442 new names in 436 calls, $0.192608, 29 s, 0 failures. The Jev cost for this task is now $6.040371 (full
  runs $6.008875 plus validation $0.031496).
- At relevance >= 75, realisasi is Rp 22.0 T in 2,577 units (2,022 kode), down from Rp 23.0 T. RUP is unchanged at Rp 51.4 T.
  At >= 50, realisasi is Rp 50.4 T, down from Rp 54.5 T.
- The previous outputs are kept in `jev/full/bak-20261119-kode-paket-key/`, not in this repo.
