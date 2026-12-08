"""Build name_scores.parquet, packages_scored.parquet, top_relevant.csv and summary_data.md in $INAPROC_JEV."""
import duckdb, os
O = os.path.expanduser(os.environ.get('INAPROC_JEV', os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + '/data/jev')) + '/'
c = duckdb.connect()
c.execute("set memory_limit='2GB'; set threads=2")
c.execute(f"""copy (select norm, arg_max(name, scored_at) name, arg_max(category, scored_at) category, arg_max(relevance, scored_at) relevance,
    arg_max(cat_conf, scored_at) cat_conf, arg_max(model, scored_at) model, arg_max(prompt, scored_at) prompt, max(scored_at) scored_at
    from read_json('{O}name_cache.jsonl', format='newline_delimited', columns={{norm:'VARCHAR',name:'VARCHAR',category:'VARCHAR',relevance:'INTEGER',
      cat_conf:'DOUBLE',model:'VARCHAR',prompt:'VARCHAR',scored_at:'VARCHAR'}}) group by norm order by norm) to '{O}name_scores.parquet' (format parquet, compression zstd)""")
c.execute(f"""create table p as select p.source, p.tahun, p.kode, p.sumber, p.unit, p.kode_rup, p.nama_paket, p.instansi, p.satker, p.value,
    p.order_value, p.jenis_pengadaan, p.metode_pengadaan, p.rup_view, p.norm, s.category, s.relevance, s.cat_conf
    from read_parquet('{O}packages_filtered.parquet') p left join read_parquet('{O}name_scores.parquet') s using (norm)""")
c.execute(f"copy (select * from p order by relevance desc nulls last, value desc) to '{O}packages_scored.parquet' (format parquet, compression zstd)")
c.execute(f"""copy (select relevance, category, value, source, tahun, kode, sumber, unit, order_value, kode_rup, instansi, satker, nama_paket,
    jenis_pengadaan, metode_pengadaan, cat_conf
    from p where relevance >= 50 order by relevance desc, value desc) to '{O}top_relevant.csv' (header)""")

q = lambda s: c.execute(s).fetchall()
names_total = q(f"select count(distinct norm) from read_parquet('{O}packages_filtered.parquet')")[0][0]
scored = q(f"select count(*) from read_parquet('{O}name_scores.parquet') s semi join (select distinct norm from read_parquet('{O}packages_filtered.parquet')) using(norm)")[0][0]
cost = q(f"select sum(cost), count(*), sum(input_tokens), sum(items), max(retries), sum(retries), min(ts), max(ts), sum(sec), max(bytes) from read_json_auto('{O}cost.jsonl')")[0]
L = []
L.append(f"COVERAGE {scored}/{names_total} = {100*scored/names_total:.3f}%")
L.append(f"COST {cost[0]:.9f} calls {cost[1]} input_tokens {cost[2]} items {cost[3]} max_retries {cost[4]} total_retries {cost[5]} wall {cost[7]-cost[6]:.0f}s summed_latency {cost[8]:.0f}s max_bytes {cost[9]}")
L.append("\n## Names per category (unique names, all years)\n\n| Category | Names | Mean relevance |\n|---|---|---|")
for r in q(f"select category, count(*), round(avg(relevance)) from read_parquet('{O}name_scores.parquet') s semi join (select distinct norm from read_parquet('{O}packages_filtered.parquet')) using(norm) group by 1 order by 2 desc"):
    L.append(f"| {r[0]} | {r[1]:,} | {r[2]:.0f} |")
for src in ('realisasi', 'rup'):
    yrs = [y for (y,) in q(f"select distinct tahun from p where source='{src}' order by 1")]
    L.append(f"\n## {src}: unique names per category per year\n\n| Category | " + " | ".join(map(str, yrs)) + " |\n|---|" + "---|" * len(yrs))
    rows = q(f"select category, tahun, count(distinct norm), sum(value) from p where source='{src}' group by 1,2")
    d = {(r[0], r[1]): (r[2], r[3]) for r in rows}
    cats = [r[0] for r in q(f"select category from p where source='{src}' group by 1 order by sum(value) desc")]
    for ct in cats: L.append(f"| {ct} | " + " | ".join(f"{d.get((ct,y),(0,0))[0]:,}" for y in yrs) + " |")
    L.append(f"\n## {src}: total value per category per year (Rp miliar)\n\n| Category | " + " | ".join(map(str, yrs)) + " |\n|---|" + "---|" * len(yrs))
    for ct in cats: L.append(f"| {ct} | " + " | ".join(f"{d.get((ct,y),(0,0))[1]/1e9:,.1f}" for y in yrs) + " |")
L.append("\n## Detail-fetch counts\n\n| Threshold | Source | Packages | Distinct kode | Value (Rp miliar) | Unique names |\n|---|---|---|---|---|---|")
for t in (75, 50):
    for r in q(f"select source, count(*), count(distinct (tahun, kode)), sum(value), count(distinct norm) from p where relevance >= {t} group by 1 order by 1"):
        L.append(f"| >= {t} | {r[0]} | {r[1]:,} | {r[2]:,} | {r[3]/1e9:,.1f} | {r[4]:,} |")
    r = q(f"select count(*), count(distinct (source, tahun, kode)), sum(value), count(distinct norm) from p where relevance >= {t}")[0]
    L.append(f"| >= {t} | all | {r[0]:,} | {r[1]:,} | {r[2]/1e9:,.1f} | {r[3]:,} |")
L.append("\n## Top 20 instansi by relevant value (relevance >= 50, ranked by realisasi value, Rp miliar)\n\n| Instansi | Realisasi value | RUP value | Packages | Top category |\n|---|---|---|---|---|")
for r in q("""select instansi, sum(value) filter (where source='realisasi'), sum(value) filter (where source='rup'), count(*), mode(category)
    from p where relevance >= 50 group by 1 order by 2 desc nulls last limit 20"""):
    L.append(f"| {r[0]} | {(r[1] or 0)/1e9:,.1f} | {(r[2] or 0)/1e9:,.1f} | {r[3]:,} | {r[4]} |")
L.append("\n## Top 30 packages (relevance >= 75, by value)\n\n| Relevance | Category | Value (Rp miliar) | Source | Year | Kode | Instansi | Package |\n|---|---|---|---|---|---|---|---|")
for r in q("select relevance, category, value, source, tahun, kode, instansi, nama_paket from p where relevance >= 75 order by value desc limit 30"):
    L.append(f"| {r[0]} | {r[1]} | {r[2]/1e9:,.1f} | {r[3]} | {r[4]} | {r[5]} | {r[6]} | {' '.join(r[7].split())[:110].replace('|','/')} |")
open(O + 'summary_data.md', 'w').write('\n'.join(L) + '\n')
print('\n'.join(L[:3]))
