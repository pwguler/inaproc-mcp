# Crawl stage

The crawler fills the R2 bucket `inaproc` with the raw INAPROC exports that `loader/load.py` turns into
Iceberg tables. It is a separate Python job (requests + DuckDB, about 6 parallel fetchers, throttled to
stay polite to the site) and its source is not part of this repository. This file is the contract the
loader depends on, written so the layout can be reproduced or replaced without reading the loader.

## Source

[data.inaproc.id](https://data.inaproc.id), four exports, one file per year, 2022-2027:

| view (R2 path) | Iceberg table | what it is |
|---|---|---|
| `view=rup` | `inaproc.rup` | RUP Anggaran: planned packages |
| `view=rup-kegiatan` | `inaproc.rup_kegiatan` | RUP Kegiatan: a second view of the same plans |
| `view=realisasi` | `inaproc.realisasi` | realized packages and transactions, with vendor |
| `view=realisasi-rup` | `inaproc.realisasi_rup` | plan vs actual per RUP |

`realisasi-rup-ppk` needs a login and is not crawled.

## R2 layout

```
s3://inaproc/
  view=<view>/tahun=<year>/part-0.parquet     # Hive-style, one file per view-year, sorted by instansi
```

The loader reads `view=*/tahun=*/part-0.parquet`, projects each year onto the union of the columns of
all years of that view (`union_by_name`), adds `satker = coalesce(nama_satuan_kerja, nama_satker)`, drops
the constant `view` column, and writes the result to Iceberg.

The original objects are never modified or deleted: the Iceberg data lives under the catalog's own table
prefix, and the crawl prefix stays as the system of record.

## Local copy (optional)

The loaders and the recon script also read a local copy of the crawl:

```
<INAPROC_DATA>/
  rup/rup_anggaran_<year>.parquet
  rup/rup_kegiatan_<year>.parquet
  realisasi_<year>.parquet
  realisasi_rup_<year>.parquet
  details/<kind>_<year>.parquet     # rup_detail, rup_sumber_dana, tender_detail, tender_jadwal,
                                    # ekatalog_barang, ekatalog_pesanan, ekatalog_rup
  jev/full/                         # Jev scoring outputs: packages_scored.parquet, name_cache.jsonl
  report/list/{pemda,kl}/candidates.parquet
```

`INAPROC_DATA` defaults to `~/handoffs/inaproc-realisasi`, the original layout.

## What the crawl has to preserve

- One row per row on the site. Do not dedupe: realisasi 2023 keeps one fully identical duplicate row,
  matching the site total.
- Source column names as crawled. The two satker spellings (`nama_satuan_kerja` vs `nama_satker`) stay
  in the file; the loader merges them.
- `view` as a constant column inside each parquet file (the loader drops it).
- Column sets that differ per year: 2027 RUP adds `cara_pengadaan_label`, 2027 RUP uses `nama_satker`,
  2024 rup-kegiatan carries both satker columns, realisasi-rup column order changes between years.

## Detail pages

Package details are fetched by id, into `details/<kind>_<year>.parquet`. Routing follows the source site:

| `sumber_transaksi` / `cara_pengadaan` | detail |
|---|---|
| `Tender` | `tender_detail` + `tender_jadwal` (`kode_paket`) |
| `E-Katalog Versi 6.0` | `ekatalog_barang` + `ekatalog_pesanan` + `ekatalog_rup` (`kode_paket`) |
| RUP (`Penyedia` and `Swakelola`) | `rup_detail` + `rup_sumber_dana` (`kode_rup`) |
| E-Katalog Versi 5.0, Pencatatan, Toko Daring, Non Tender | no detail page on the site |

Request budget: relevance >= 75 packages plus a seeded random sample of about 2,000 per year per kind
(all of 2027). The sample is dominated by ordinary construction and goods, so treat a details table on
its own as a sample of the market, not a tech catalogue. Join through `inaproc.packages` when you want
the high-relevance slice.

## Jev scoring

The `category` and `relevance` columns on `inaproc.packages` come from a separate LLM scoring pass over
the normalized package names (`typesafe/jev-1.14`, prompt `v2`), cached by name in
`jev/full/name_cache.jsonl` and stored at `round(jev_score * 25)` on a 0-100 scale. Scores stay local;
only the derived parquet is loaded. `loader/build_packages_extra.py` rebuilds the Rp 100-500 juta slice
from the cache.
