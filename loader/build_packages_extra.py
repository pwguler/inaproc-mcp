"""Build derived/packages_extra.parquet: RUP packages at Rp 100-500 juta scored by Jev
and not already in $INAPROC_JEV/packages_scored.parquet.

Scores come from $INAPROC_JEV/name_cache.jsonl (same prompt v2 and model as the original
packages_scored run). Relevance is already stored as round(jev_score * 25), integer 0-100.
Category labels are the same nine labels. No scale conversion is applied.

Rows are taken from $INAPROC_REPORT/list/pemda/candidates.parquet and list/kl/candidates.parquet.
Packages present in both lists are kept once and tagged pemda_100jt (they are pemda instansi
that the K/L list also kept as coding/AI-learning packages).

Run from the repo root:
  bash -lc 'uv run -q --with duckdb python loader/build_packages_extra.py'

Config (env; defaults are relative to the repo root):
  INAPROC_DATA    the crawl data dir (default <repo>/data)
  INAPROC_JEV     the Jev work dir (default $INAPROC_DATA/jev)
  INAPROC_REPORT  the report dir holding list/{pemda,kl}/candidates.parquet (default $INAPROC_DATA/report)
Output: <repo>/derived/packages_extra.parquet.
"""
import os
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.path.expanduser(os.environ.get("INAPROC_DATA", str(ROOT / "data"))))
JEV = Path(os.path.expanduser(os.environ.get("INAPROC_JEV", str(DATA / "jev"))))
REPORT = Path(os.path.expanduser(os.environ.get("INAPROC_REPORT", str(DATA / "report"))))
OUT = ROOT / "derived" / "packages_extra.parquet"
OUT.parent.mkdir(parents=True, exist_ok=True)

c = duckdb.connect()
c.execute("set memory_limit='3GB'; set threads=2")

c.execute(f"""
create temp table scores as
select norm,
       arg_max(category, scored_at) category,
       arg_max(relevance, scored_at) relevance,
       arg_max(cat_conf, scored_at) cat_conf
from read_json('{JEV}/name_cache.jsonl', format='newline_delimited',
     columns={{norm:'VARCHAR', category:'VARCHAR', relevance:'INTEGER',
               cat_conf:'DOUBLE', scored_at:'VARCHAR'}})
group by norm
""")
print("scores", c.execute("select count(*) from scores").fetchone()[0], flush=True)

c.execute(f"""
create temp table ps as
select source, tahun, kode from read_parquet('{JEV}/packages_scored.parquet')
""")

ang = " union all ".join(
    f"select {y} tahun, cast(kode_rup as varchar) kode "
    f"from read_parquet('{DATA}/rup/rup_anggaran_{y}.parquet')"
    for y in range(2023, 2028)
)
# 2023 Anggaran repeats 74 kode_rup for unrelated packages; existence check must be distinct
c.execute(f"create temp table ang as select distinct tahun, kode from ({ang})")


def cand(path, batch):
    return f"""
    select 'rup' source, tahun, kode_rup kode,
           cast(null as varchar) sumber, cast(null as varchar) unit,
           kode_rup, nama_paket, instansi, satker, value,
           cast(null as double) order_value, jenis_pengadaan, metode_pengadaan,
           norm, '{batch}' score_batch
    from read_parquet('{path}')
    """


pemda = REPORT / "list/pemda/candidates.parquet"
kl = REPORT / "list/kl/candidates.parquet"
c.execute(f"""
create temp table raw as
select * from ({cand(pemda, 'pemda_100jt')})
union all
select * from ({cand(kl, 'kl_100jt')})
""")

overlap = c.execute("""
select count(*) from (
  select tahun, kode from raw where score_batch = 'pemda_100jt'
  intersect
  select tahun, kode from raw where score_batch = 'kl_100jt'
)
""").fetchone()[0]
overlap_extra = c.execute("""
select count(*) from (
  select tahun, kode from raw where score_batch = 'pemda_100jt'
  intersect
  select tahun, kode from raw where score_batch = 'kl_100jt'
) x
where not exists (
  select 1 from ps p where p.source = 'rup' and p.tahun = x.tahun and p.kode = x.kode
)
""").fetchone()[0]
print("overlap pemda/kl", overlap, "of which extra", overlap_extra, flush=True)

c.execute("""
create temp table extra as
select r.source, r.tahun, r.kode, r.sumber, r.unit, r.kode_rup, r.nama_paket, r.instansi, r.satker,
       r.value, r.order_value, r.jenis_pengadaan, r.metode_pengadaan,
       case when a.kode is not null then 'anggaran' else 'kegiatan' end rup_view,
       r.norm, s.category, s.relevance, s.cat_conf, r.score_batch
from (
  select * from raw
  qualify row_number() over (
    partition by tahun, kode
    order by case when score_batch = 'pemda_100jt' then 1 else 2 end
  ) = 1
) r
left join scores s using (norm)
left join ang a using (tahun, kode)
where not exists (
  select 1 from ps p
  where p.source = r.source and p.tahun = r.tahun and p.kode = r.kode
)
""")

n, distinct, unscored, dups, vmin, vmax = c.execute("""
select count(*), count(distinct (source, tahun, kode)),
       count(*) filter (where category is null or relevance is null),
       count(*) - count(distinct (source, tahun, kode)),
       min(value), max(value)
from extra
""").fetchone()
assert unscored == 0, f"unscored rows: {unscored}"
assert dups == 0 and n == distinct, f"duplicate keys: {dups}"
assert vmin >= 1e8 and vmax < 5e8, (vmin, vmax)

c.execute(f"""
copy (
  select source, tahun, kode, sumber, unit, kode_rup, nama_paket, instansi, satker,
         value, order_value, jenis_pengadaan, metode_pengadaan, rup_view, norm,
         category, relevance, cat_conf, score_batch
  from extra
  order by tahun, score_batch, kode
) to '{OUT}' (format parquet, compression zstd)
""")
print("wrote", OUT, "rows", n, flush=True)
print("by_batch", c.execute(
    "select score_batch, count(*), min(value), max(value) from extra group by 1 order by 1"
).fetchall(), flush=True)
print("by_year_batch", c.execute(
    "select tahun, score_batch, count(*) from extra group by 1,2 order by 1,2"
).fetchall(), flush=True)
print("rup_view", c.execute("select rup_view, count(*) from extra group by 1 order by 1").fetchall(), flush=True)
print("cats_added", c.execute(
    "select category, count(*), round(sum(value)/1e12, 3) from extra group by 1 order by 2 desc"
).fetchall(), flush=True)
print("rel_added", c.execute("""
select case when relevance >= 75 then 'ge75' when relevance >= 50 then '50-74'
            when relevance >= 25 then '25-49' else 'lt25' end band,
       count(*), round(sum(value)/1e12, 3)
from extra group by 1 order by 1
""").fetchall(), flush=True)

# join check against local RUP files
keg = " union all ".join(
    f"select {y} tahun, cast(kode_rup as varchar) kode "
    f"from read_parquet('{DATA}/rup/rup_kegiatan_{y}.parquet')"
    for y in range(2023, 2028)
)
c.execute(f"create temp table keg as select distinct tahun, kode from ({keg})")
print("join_anggaran", c.execute("""
select count(*) matched, (select count(*) from extra where rup_view='anggaran') total
from extra e join ang a using (tahun, kode) where e.rup_view='anggaran'
""").fetchone(), flush=True)
print("join_kegiatan", c.execute("""
select count(*) matched, (select count(*) from extra where rup_view='kegiatan') total
from extra e join keg k using (tahun, kode) where e.rup_view='kegiatan'
""").fetchone(), flush=True)
print("kegiatan_also_in_anggaran", c.execute("""
select count(*) from extra e join ang a using (tahun, kode) where e.rup_view='kegiatan'
""").fetchone()[0], flush=True)
