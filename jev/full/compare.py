import csv, json, sys, collections, re
cache = sys.argv[1] if len(sys.argv) > 1 else 'val_cache.jsonl'
old = list(csv.DictReader(open('../test1000.csv')))
new = {}
for l in open(cache): d = json.loads(l); new[d['norm']] = d
out = []
for o in old:
    n = new[' '.join(o['name'].lower().split())]
    out.append({**{k: o[k] for k in ['name','source','instansi','value','pick']}, 'category_v1': o['category'], 'relevance_v1': int(o['relevance']),
                'category': n['category'], 'relevance': n['relevance'], 'cat_conf': n['cat_conf']})
with open('test1000_v2.csv','w',newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
c1 = collections.Counter(r['category_v1'] for r in out); c2 = collections.Counter(r['category'] for r in out)
print('| Category | v1 | v2 |'); print('|---|---|---|')
for k in sorted(set(c1)|set(c2), key=lambda k: -c1[k]): print(f'| {k} | {c1[k]} | {c2[k]} |')
ch = collections.Counter((r['category_v1'], r['category']) for r in out if r['category_v1'] != r['category'])
print('\nchanged', sum(ch.values())); [print(f'| {a} | {b} | {n} |') for (a,b),n in ch.most_common()]
for t in (50,75): print(f'rel>={t}: v1 {sum(r["relevance_v1"]>=t for r in out)} v2 {sum(r["relevance"]>=t for r in out)}')
print('mean rel Others v1 %.1f v2 %.1f' % (sum(r['relevance_v1'] for r in out if r['category_v1'].startswith('Others'))/c1['Others (non-tech)'],
      sum(r['relevance'] for r in out if r['category'].startswith('Others'))/c2['Others (non-tech)']))
KNOWN = r'opmi lumera|operating light|publikasi di media online|advertorial|iklan/reklame|penyelenggaraan kegiatan promosi|pengelolaan promosi asn|belanja media online|genset|\bac\b|chiller|lampu|led|videotron|mekanikal|alsintor|alsintan|penyidikan kasus|server ai|peralatan praktik|alat peraga tik|fortigate|antivirus|waf|pemutakhiran data pemilih|peta foto|instalasi pengaman'
print('\nknown cases')
for r in out:
    if re.search(KNOWN, r['name'], re.I): print(f"| {r['name'][:70]} | {r['category_v1']} {r['relevance_v1']} | {r['category']} {r['relevance']} |")
