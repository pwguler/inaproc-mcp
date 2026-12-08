"""Detail-fetch targets for `python -m crawler.crawl details --targets`: packages at relevance >= MIN_REL (default 75).

Writes detail_targets_rel<MIN_REL>.csv with columns source, tahun, kode, sumber:
- realisasi: kode_paket and sumber_transaksi of each relevant package or E-Katalog 5.0 item;
  the crawler routes them by sumber (Tender -> detail + jadwal, E-Katalog 6.0 -> ekatalog, others have no page).
- rup: every relevant RUP kode_rup, plus the kode_rup of those realisasi rows (a ';'-separated list on
  some rows), once per kode at its earliest year. sumber is empty.
Reads and writes $INAPROC_JEV. Run: python jev/make_detail_targets.py [MIN_REL]
"""
import os
import sys

import duckdb

J = os.path.expanduser(os.environ.get("INAPROC_JEV", os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + "/data/jev"))
MIN_REL = int(sys.argv[1]) if len(sys.argv) > 1 else 75
OUT = f"{J}/detail_targets_rel{MIN_REL}.csv"
c = duckdb.connect()
c.execute(f"create temp table t as select source, tahun, kode, sumber, kode_rup from '{J}/packages_scored.parquet' where relevance >= {MIN_REL}")
c.execute(f"""copy (
  select distinct 'realisasi' source, tahun, kode, sumber from t where source = 'realisasi'
  union all
  select 'rup', min(tahun), kode, '' from (
    select tahun, kode from t where source = 'rup'
    union all select tahun, trim(unnest(string_split(kode_rup, ';'))) from t where source = 'realisasi' and kode_rup is not null)
  where kode <> '' group by kode
  order by source, tahun, kode) to '{OUT}' (header)""")
for row in c.execute(f"select source, sumber, count(*) n from '{OUT}' group by all order by 1, 3 desc").fetchall():
    print(*row, sep="\t")
