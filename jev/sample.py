import pyarrow as pa, pyarrow.parquet as pq, pyarrow.compute as pc, random, csv, json, os, re, sys
D=os.path.expanduser(os.environ.get('INAPROC_DATA', '~/handoffs/inaproc-realisasi/data')) + '/'
OUT=os.path.dirname(os.path.abspath(__file__)) + '/'
NEG=r"(?i)(perjalanan dinas|\batk\b|alat tulis|makan|minum|konsumsi|\bobat\b|\btab\b|\bmg\b|kapsul|sirup|injeksi|honor|\bbbm\b|bahan bakar|listrik|sewa gedung|seragam|pakaian|langganan air|\bpdam\b|kertas|tinta|toner|snack|catering|katering|rapat|perjalanan|transport|uang saku|belanja pegawai|gaji|tunjangan|pemeliharaan gedung|kebersihan|cleaning|alat kesehatan|bahan medis|reagen|beras|sembako|pupuk|benih|bibit|semen|pasir|aspal)"
TECH=re.compile(r"aplikasi|sistem informasi|software|perangkat lunak|lisensi|server|\bdata\b|\bai\b|kecerdasan|analitik|analytic|cctv|kamera|drone|siber|cyber|intelijen|monitoring media|media monitoring|sosial media|media sosial|jaringan|\btik\b|digital|website|dashboard",re.I)
def norm(s): return ' '.join((s or '').lower().split())
def load(path,key,rup):
    cols=[key,'total_nilai','jenis_pengadaan','metode_pengadaan','nama_paket','nama_instansi']+(['cara_pengadaan'] if rup else [])
    pf=pq.ParquetFile(path); allv=[]; keep=[]; rows=0
    for b in pf.iter_batches(batch_size=500_000,columns=cols):
        t=pa.Table.from_batches([b]); rows+=t.num_rows
        v=pc.cast(t['total_nilai'],pa.float64(),safe=False) if t['total_nilai'].type!=pa.float64() else t['total_nilai']
        allv.append(pa.table({'k':t[key],'v':pc.fill_null(v,0.0)}))
        jp=pc.fill_null(t['jenis_pengadaan'],''); mp=pc.fill_null(t['metode_pengadaan'],''); nm=pc.fill_null(t['nama_paket'],'')
        bad=pc.match_substring(jp,'konstruksi',ignore_case=True)
        bad=pc.or_(bad,pc.equal(pc.utf8_lower(pc.utf8_trim_whitespace(mp)),'dikecualikan'))
        if rup: bad=pc.or_(bad,pc.not_equal(pc.fill_null(t['cara_pengadaan'],''),'Penyedia'))
        bad=pc.or_(bad,pc.match_substring_regex(nm,NEG))
        k=t.filter(pc.invert(bad)).select([key,'nama_paket','nama_instansi'])
        keep.append(k)
    V=pa.concat_tables(allv).group_by('k').aggregate([('v','sum')])
    K=pa.concat_tables(keep).group_by(key,use_threads=False).aggregate([('nama_paket','first'),('nama_instansi','first')])
    K=K.join(V,key,'k')
    K=K.filter(pc.greater_equal(K['v_sum'],5e8))
    return rows,V.num_rows,K
out={}
stats={}
for src,path,key,rup in [('realisasi',D+'realisasi_2025.parquet','kode_paket',False),('rup',D+'rup/rup_anggaran_2025.parquet','kode_rup',True)]:
    rows,npk,K=load(path,key,rup)
    d={}
    for n,i,v in zip(K['nama_paket_first'].to_pylist(),K['nama_instansi_first'].to_pylist(),K['v_sum'].to_pylist()):
        nn=norm(n)
        if not nn: continue
        if nn not in d or v>d[nn][2]: d[nn]=(n.strip(),i,v)
    stats[src]={'rows':rows,'packages':npk,'pkgs_pass_filter_ge500jt':K.num_rows,'unique_names':len(d),'tech_kw_names':sum(1 for x in d if TECH.search(x))}
    out[src]=d; print(src,stats[src],flush=True)
allu=set(out['realisasi'])|set(out['rup'])
stats['union_unique_names']=len(allu)
random.seed(42)
# 150 tech (75/75), rest random (425/425), no dup names across
chosen={}
for src in ['realisasi','rup']:
    names=sorted(out[src]); tech=[n for n in names if TECH.search(n)]
    random.shuffle(tech); c=0
    for n in tech:
        if c>=75: break
        if n not in chosen: chosen[n]=(src,'tech'); c+=1
for src in ['realisasi','rup']:
    names=[n for n in sorted(out[src]) if n not in chosen]; random.shuffle(names); c=0
    for n in names:
        if c>=425: break
        chosen[n]=(src,'random'); c+=1
rows=[]
for n,(src,how) in chosen.items():
    name,inst,v=out[src][n]; rows.append({'name':name,'source':src,'instansi':inst,'value':round(v),'pick':how})
random.shuffle(rows)
with open(OUT+'sample1000.csv','w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
json.dump(stats,open(OUT+'filter_stats_2025.json','w'),indent=1)
print(len(rows),stats)
