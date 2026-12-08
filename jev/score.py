"""Score names with Jev, resumable. Usage: score.py [names.csv cache.jsonl cost.jsonl [workers]]
Defaults: $INAPROC_JEV/names.csv, name_cache.jsonl, cost.jsonl, 4 workers.
names.csv columns: norm, name, instansi. cache.jsonl gets one line per scored norm; norms already there are skipped."""
import csv, json, os, sys, time, threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from jevlib import build, call, batches, parse, PROMPT_VERSION

J = os.path.expanduser(os.environ.get('INAPROC_JEV', os.path.dirname(os.path.dirname(os.path.abspath(__file__))) + '/data/jev'))
src, cache, costlog = sys.argv[1:4] if len(sys.argv) > 3 else (f'{J}/names.csv', f'{J}/name_cache.jsonl', f'{J}/cost.jsonl')
workers = int(sys.argv[4]) if len(sys.argv) > 4 else 4
csv.field_size_limit(10**9)
done = set()
if os.path.exists(cache):
    for l in open(cache):
        try: done.add(json.loads(l)['norm'])
        except Exception: pass  # torn last line after a crash
seen, rows = set(done), []
for r in csv.DictReader(open(src, newline='')):
    if r['norm'] not in seen: seen.add(r['norm']); rows.append(r)
bs = batches(rows)
print(f'cached {len(done)}, to score {len(rows)} in {len(bs)} calls', flush=True)
lock = threading.Lock()
fc, fl = open(cache, 'a'), open(costlog, 'a')
stats = {'calls': 0, 'cost': 0.0, 'err': 0}


def work(b):
    r, dt, sz, retries = call(build(b))
    res = parse(b, r['answers'])
    u = r.get('usage', {})
    with lock:
        fl.write(json.dumps({'ts': time.time(), 'items': len(b), 'bytes': sz, 'sec': round(dt, 3), 'retries': retries, 'id': r.get('id'),
                             'model': r.get('model'), 'input_tokens': u.get('input_tokens'), 'output_tokens': u.get('output_tokens'), 'cost': u.get('cost')}) + '\n')
        for it, (cat, rel, conf) in zip(b, res):
            fc.write(json.dumps({'norm': it['norm'], 'name': it['name'], 'category': cat, 'relevance': rel, 'cat_conf': conf,
                                 'model': r.get('model'), 'prompt': PROMPT_VERSION, 'scored_at': time.strftime('%Y-%m-%dT%H:%M:%S')}) + '\n')
        fc.flush(); fl.flush()
        stats['calls'] += 1; stats['cost'] += u.get('cost') or 0
        if stats['calls'] % 100 == 0:
            print(f"{stats['calls']}/{len(bs)} calls, ${stats['cost']:.4f}", flush=True)


t0 = time.time()
with ThreadPoolExecutor(workers) as ex:
    for f in as_completed([ex.submit(work, b) for b in bs]):
        try: f.result()
        except Exception as e:
            stats['err'] += 1; print('batch failed:', str(e)[:300], flush=True)
print(f"done calls {stats['calls']} failed {stats['err']} cost ${stats['cost']:.6f} wall {time.time()-t0:.1f}s", flush=True)
sys.exit(1 if stats['err'] else 0)
