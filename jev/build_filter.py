"""Filter INAPROC realisasi + RUP 2022-2027 into $INAPROC_JEV/packages_filtered.parquet, names.csv and filter_stats.json."""
import duckdb, json, os, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
D = os.path.expanduser(os.environ.get('INAPROC_DATA', f'{ROOT}/data')) + '/'
OUT = os.path.expanduser(os.environ.get('INAPROC_JEV', f'{ROOT}/data/jev')) + '/'
os.makedirs(OUT, exist_ok=True)
YEARS = range(2022, 2028)
# non-tech drop list = /tmp/fcount.py minus over-broad "transport" and "rapat"
NEG = (r"(?i)(perjalanan dinas|\batk\b|alat tulis|makan|minum|konsumsi|\bobat\b|\btab\b|\bmg\b|kapsul|sirup|injeksi|honor|\bbbm\b|bahan bakar|"
       r"listrik|sewa gedung|seragam|pakaian|langganan air|\bpdam\b|kertas|tinta|toner|snack|catering|katering|perjalanan|uang saku|"
       r"belanja pegawai|gaji|tunjangan|pemeliharaan gedung|kebersihan|cleaning|alat kesehatan|bahan medis|reagen|beras|sembako|pupuk|"
       r"benih|bibit|semen|pasir|aspal)")
# a name that also matches a tech keyword is never dropped by NEG
TECH = (r"(?i)(aplikasi|sistem|software|perangkat lunak|\bdata\b|digital|\btik\b|\bict\b|server|jaringan|cctv|kamera|drone|siber|cyber|"
        r"intelijen|monitoring|media sosial|sosial media|\bai\b|artificial intelligence|kecerdasan|analitik|analytic|dashboard|website|lisensi|license)")
NORM = "lower(trim(regexp_replace(nama_paket, '\\s+', ' ', 'g')))"
PASS = (f"(coalesce(jenis_pengadaan,'') not ilike '%konstruksi%' and lower(trim(coalesce(metode_pengadaan,''))) <> 'dikecualikan' "
        f"and not (regexp_matches(coalesce(nama_paket,''), '{NEG}') and not regexp_matches(coalesce(nama_paket,''), '{TECH}')))")
EK5 = 'E-Katalog Versi 5.0'
SCORES = OUT + 'name_scores.parquet'

c = duckdb.connect()
c.execute(f"set memory_limit='3GB'; set threads=2; set preserve_insertion_order=false; set temp_directory='{OUT}duck_tmp'")
c.execute(f"create temp table cached as select norm, relevance from read_parquet('{SCORES}')" if os.path.exists(SCORES)
          else "create temp table cached (norm varchar, relevance integer)")


def satker(path):
    cols = {r[0] for r in c.execute(f"describe select * from read_parquet('{path}')").fetchall()}
    have = [x for x in ('nama_satuan_kerja', 'nama_satker') if x in cols]
    return f"coalesce({', '.join(have)})" if len(have) > 1 else have[0]


parts, stats = [], {}
for y in YEARS:
    t0 = time.time()
    f = f"{D}realisasi_{y}.parquet"
    # realisasi package = (kode_paket, sumber_transaksi): one kode_paket can carry unrelated packages of different sumber.
    # value = sum of total_nilai over the package's rows; it passes if any row passes (Swakelola is not Penyedia)
    # and the value is >= Rp 500 juta.
    c.execute(f"""create or replace temp view rr as select kode_paket, sumber_transaksi, kode_rup, nama_paket, {NORM} norm,
        nama_instansi, {satker(f)} satker, jenis_pengadaan, metode_pengadaan, coalesce(total_nilai,0) v,
        {PASS} and coalesce(metode_pengadaan,'') <> 'Swakelola' p from read_parquet('{f}')""")
    # E-Katalog 5.0 rows are the items of one order. An order holding an item already scored >= 50 is split into
    # item units, so its other items (ATK and the like) do not count as relevant spend. Other orders stay whole,
    # named by their largest item that has a score, else their largest item.
    c.execute(f"""create or replace temp table pk as select kode_paket, sumber_transaksi, sum(v) order_value,
        bool_or(sumber_transaksi = '{EK5}' and p and norm in (select norm from cached where relevance >= 50)) split
        from rr group by all having bool_or(p) and sum(v) >= 5e8""")
    cols = ("any_value(kode_rup) filter (where p) kode_rup, any_value(nama_instansi) filter (where p) instansi, "
            "any_value(satker) filter (where p) satker, any_value(jenis_pengadaan) filter (where p) jenis_pengadaan, "
            "any_value(metode_pengadaan) filter (where p) metode_pengadaan, sum(v) value, any_value(order_value) order_value")
    q = f"""select 'realisasi' source, {y} tahun, kode_paket kode, sumber_transaksi sumber, 'package' unit,
          arg_max(nama_paket, v + case when norm in (select norm from cached) then 1e18 else 0 end) filter (where p) nama_paket, {cols}
        from rr join pk using (kode_paket, sumber_transaksi) where not split group by kode_paket, sumber_transaksi
        union all by name
        select 'realisasi' source, {y} tahun, kode_paket kode, sumber_transaksi sumber, 'item' unit, any_value(nama_paket) nama_paket, {cols}
        from rr join pk using (kode_paket, sumber_transaksi) where split and p group by kode_paket, sumber_transaksi, norm"""
    c.execute(f"create or replace temp table r{y} as {q}")
    st = c.execute(f"""select count(*), count(distinct kode_paket),
        count(*) filter (where regexp_matches(coalesce(nama_paket,''), '{NEG}')),
        count(*) filter (where regexp_matches(coalesce(nama_paket,''), '{NEG}') and regexp_matches(coalesce(nama_paket,''), '{TECH}'))
        from read_parquet('{f}')""").fetchone()
    u = c.execute(f"select count(distinct (kode, sumber)), count(*), count(distinct kode) filter (where unit = 'item') from r{y}").fetchone()
    stats[f'realisasi_{y}'] = dict(rows=st[0], kode_paket=st[1], neg_rows=st[2], neg_rows_rescued_by_tech=st[3],
                                   pkgs_pass_ge500jt=u[0], units=u[1], ek5_orders_split=u[2])
    # RUP: anggaran view, plus kegiatan rows whose kode_rup is missing from anggaran
    fa, fk = f"{D}rup/rup_anggaran_{y}.parquet", f"{D}rup/rup_kegiatan_{y}.parquet"
    sel = lambda fp, view: (f"select '{view}' rup_view, kode_rup, nama_paket, nama_instansi, {satker(fp)} satker, jenis_pengadaan, metode_pengadaan, "
                            f"cara_pengadaan, total_nilai from read_parquet('{fp}')")
    c.execute(f"create or replace temp table ru{y} as {sel(fa,'anggaran')} union all "
              f"select * from ({sel(fk,'kegiatan')}) where kode_rup not in (select kode_rup from read_parquet('{fa}'))")
    c.execute(f"""create or replace temp table p{y} as select 'rup' source, {y} tahun, kode_rup kode, kode_rup, nama_paket, nama_instansi instansi, satker,
        jenis_pengadaan, metode_pengadaan, coalesce(total_nilai,0) value, rup_view
        from ru{y} where {PASS} and cara_pengadaan = 'Penyedia' and coalesce(total_nilai,0) >= 5e8""")
    st = c.execute(f"""select count(*), count(*) filter (where rup_view='kegiatan'),
        count(*) filter (where regexp_matches(coalesce(nama_paket,''), '{NEG}')),
        count(*) filter (where regexp_matches(coalesce(nama_paket,''), '{NEG}') and regexp_matches(coalesce(nama_paket,''), '{TECH}')) from ru{y}""").fetchone()
    stats[f'rup_{y}'] = dict(packages=st[0], kegiatan_only_added=st[1], neg_rows=st[2], neg_rows_rescued_by_tech=st[3],
                             pkgs_pass_ge500jt=c.execute(f"select count(*) from p{y}").fetchone()[0])
    c.execute(f"drop table ru{y}")
    parts += [f"select * from r{y}", f"select * from p{y}"]
    print(y, stats[f'realisasi_{y}'], stats[f'rup_{y}'], f'{time.time()-t0:.0f}s', flush=True)

c.execute(f"create or replace temp table allp as select *, {NORM} norm from ({' union all by name '.join(parts)}) where nullif(trim(nama_paket),'') is not null")
c.execute(f"copy (select * from allp order by norm, source, tahun) to '{OUT}packages_filtered.parquet' (format parquet, compression zstd)")
# one row per unique name; instansi from the largest package (as in the test)
c.execute(f"""copy (select norm, arg_max(trim(nama_paket), value) name, arg_max(instansi, value) instansi, count(*) packages, sum(value) value
    from allp group by norm order by norm) to '{OUT}names.csv' (header)""")
for (src, y, pk, nm) in c.execute("select source, tahun, count(*), count(distinct norm) from allp group by all order by 1,2").fetchall():
    stats[f'{src}_{y}']['unique_names'] = nm
for src, nm in c.execute("select source, count(distinct norm) from allp group by 1").fetchall():
    stats[f'{src}_all_years_unique_names'] = nm
stats['union_unique_names'] = c.execute("select count(distinct norm) from allp").fetchone()[0]
stats['packages_total'] = c.execute("select count(*) from allp").fetchone()[0]
json.dump(stats, open(OUT + 'filter_stats.json', 'w'), indent=1)
print(json.dumps(stats, indent=1))
