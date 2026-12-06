import csv, json, time, os
from concurrent.futures import ThreadPoolExecutor
from jevlib import build_compact, call
BS, MAXB, WORKERS = 30, 31000, 4  # stay under ~32 KB: larger requests switch Jev to long-context mode
rows = list(csv.DictReader(open('sample1000.csv')))
batches = []
i = 0
while i < len(rows):
    n = BS
    while n > 1 and len(json.dumps(build_compact(rows[i:i+n]))) > MAXB: n -= 2
    batches.append(rows[i:i+n]); i += n
done = {}
if os.path.exists('answers.jsonl'):
    for l in open('answers.jsonl'): d = json.loads(l); done[d['batch']] = d
def work(bi):
    if bi in done: return done[bi]
    b = batches[bi]; r, dt, sz, retries = call(build_compact(b))
    u = r.get('usage', {})
    log = {'batch': bi, 'items': len(b), 'bytes': sz, 'sec': round(dt, 3), 'retries': retries, 'id': r.get('id'),
           'model': r.get('model'), 'input_tokens': u.get('input_tokens'), 'output_tokens': u.get('output_tokens'), 'cost': u.get('cost')}
    with open('cost.jsonl', 'a') as f: f.write(json.dumps(log) + '\n')
    d = {'batch': bi, 'answers': r['answers']}
    with open('answers.jsonl', 'a') as f: f.write(json.dumps(d) + '\n')
    return d
t0 = time.time()
with ThreadPoolExecutor(WORKERS) as ex: res = list(ex.map(work, range(len(batches))))
print('batches', len(batches), 'sizes', sorted({len(b) for b in batches}), 'wall', round(time.time() - t0, 2))
FULL = {'ai_genai': 'AI & GenAI', 'bigdata_analytics': 'Big Data & executive analytics', 'intel_osint': 'Intelijen & OSINT',
        'socmed_buzzer': 'Social media buzzer/amplification & opinion campaigns', 'vision_surveillance': 'Vision & surveillance',
        'intel_cyber': 'Intelligence tools & cyber', 'automation_apps': 'Automation & apps', 'supporting_tech': 'Supporting tech',
        'others': 'Others (non-tech)'}
out = []
for b, d in zip(batches, res):
    a = d['answers']
    for k, it in enumerate(b, 1):
        c, s = a[f'c{k}'], a[f'r{k}']
        if c.get('type') != 'choice' or s.get('type') != 'score': raise SystemExit(f'bad answer {c} {s}')
        out.append({'name': it['name'], 'source': it['source'], 'instansi': it['instansi'], 'value': it['value'],
                    'category': FULL[c['choice']], 'relevance': round(s['score'] * 25),
                    'cat_conf': round(c.get('confidence', 0), 3), 'pick': it['pick']})
with open('test1000.csv', 'w', newline='') as f:
    w = csv.DictWriter(f, fieldnames=list(out[0])); w.writeheader(); w.writerows(out)
print('rows', len(out))
