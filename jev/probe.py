import json,sys
from jevlib import build, call
items=[{"name":"Pengadaan Sistem Analitik Media Sosial","instansi":"Badan Intelijen Negara"},
 {"name":"Belanja Modal Kendaraan Dinas Roda Empat","instansi":"Pemkab Bogor"},
 {"name":"Pembangunan Aplikasi Satu Data","instansi":"Diskominfo Jabar"},
 {"name":"Pengadaan CCTV Analytic Face Recognition","instansi":"Polda Metro Jaya"},
 {"name":"Jasa Pengelolaan Media Sosial dan Kontra Narasi","instansi":"Kemhan"},
 {"name":"Pengadaan Laptop","instansi":"Kemenkeu"},
 {"name":"Lisensi Microsoft 365","instansi":"Kemenkes"},
 {"name":"Alat Lawful Interception","instansi":"Kejaksaan Agung"},
 {"name":"Pengadaan Seragam Dinas","instansi":"Pemkot Medan"},
 {"name":"Jasa Konsultansi Perencanaan Jembatan","instansi":"PUPR"}]
for n in [1,10,25,50]:
    its=(items*5)[:n]
    try:
        r,dt,sz,a=call(build(its))
        u=r.get('usage',{}); ans=r['answers']
        print(n,'items bytes',sz,'tokens',u.get('input_tokens'),'cost',u.get('cost'),'sec',round(dt,2),'retries',a)
        if n==10:
            for i in range(10): print(' ',items[i]['name'],'|',ans[f"c{i+1}"].get('choice'),round(ans[f"c{i+1}"].get('confidence',0),2),'| rel',ans[f"r{i+1}"].get('score'))
    except Exception as e: print(n,'ERR',e)
