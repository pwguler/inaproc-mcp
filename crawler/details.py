"""`details`: per-package detail, jadwal, ekatalog and RUP pages, appended to raw JSONL."""

import concurrent.futures as cf
import gzip
import json
import random
import time
import zlib

from .common import RAW, client
from .exports import iter_export_rows
from .inaproc import Pacer, log

DETAIL_KINDS = {
    # sumber_transaksi values (as exported) -> endpoints, per the page's own routing:
    # "katalog" in sumber -> ekatalog view; "tender" in sumber -> detail + jadwal.
    "tender": lambda s: s.startswith("Tender"),
    "nontender": lambda s: s.startswith("Non Tender"),
    "ekatalog": lambda s: s == "E-Katalog Versi 6.0",
    "rup": None,  # /rup/detail by kode_rup; not routed from realisasi, so it needs --targets
}


def load_targets(path):
    """{(source, tahun): [(kode, sumber), ...]} from a make_detail_targets.py CSV."""
    import csv
    out = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            out.setdefault((r["source"], int(r["tahun"])), []).append((r["kode"], r["sumber"]))
    return out


def target_kodes(targets, kind, y):
    if kind == "rup":
        return {k for k, _ in targets.get(("rup", y), [])}
    return {k for k, s in targets.get(("realisasi", y), []) if DETAIL_KINDS[kind](s)}


def seen_kodes(out):
    """Kodes already saved in a raw detail file. A killed run leaves its last gzip member without a
    trailer, and gzip cannot read past that once another member is appended, so such a file is first
    rewritten with its complete lines."""
    if not out.exists():
        return set()
    try:
        with gzip.open(out, "rt") as f:
            return {json.loads(line)["kode"] for line in f}
    except (EOFError, OSError, ValueError, zlib.error):
        pass
    raw, data = out.read_bytes(), b""
    while raw:
        d = zlib.decompressobj(31)
        try:
            data += d.decompress(raw)
        except zlib.error:
            break
        raw = d.unused_data if d.eof else b""
    recs = []
    for line in data.split(b"\n"):
        try:
            recs.append(json.loads(line))
        except ValueError:
            pass
    tmp = out.with_name(out.name + ".tmp")
    with gzip.open(tmp, "wt") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in recs)
    tmp.rename(out)
    log(f"repaired {out}: kept {len(recs)} complete records")
    return {r["kode"] for r in recs}


def has_detail(r):
    return bool(((r.get("detail") or r.get("ekatalog") or {}).get("detail")) or (r.get("rup") or {}).get("main"))


def detail_one(kind, kode, pacer):
    c = client(pacer)
    if kind == "rup":  # the page also sends kind=Penyedia/Swakelola; the answer is the same without it
        return {"rup": c.get("/rup/detail", {"kode": kode})}
    if kind == "ekatalog":
        return {"ekatalog": c.get("/realisasi/detail/ekatalog", {"kode": kode})}
    det = c.get("/realisasi/detail", {"kode": kode})
    kt = ((det or {}).get("detail") or {}).get("kode_tender") or kode
    jad = c.get("/realisasi/detail/jadwal", {"kode_tender": kt}) if det.get("detail") else {"jadwal": []}
    return {"detail": det, "jadwal": jad}


def cmd_details(a):
    pacer = Pacer(a.interval)
    targets = load_targets(a.targets) if a.targets else None
    if targets is None and "rup" in a.kinds:
        raise SystemExit("details --kinds rup needs --targets")
    for y in a.years:
        for kind in a.kinds:
            out = RAW / "details" / kind / f"{y}.jsonl.gz"
            out.parent.mkdir(parents=True, exist_ok=True)
            seen = seen_kodes(out)
            if targets is not None:
                todo = sorted(target_kodes(targets, kind, y) - seen)
            else:
                todo = sorted({r["kode_paket"] for r in iter_export_rows("realisasi", y)
                               if DETAIL_KINDS[kind](r["sumber_transaksi"])} - seen)
            if a.sample:
                random.Random(y).shuffle(todo)
                todo = todo[:max(0, a.sample - len(seen))]
            log(f"details {kind} {y}: {len(seen)} done, {len(todo)} to fetch")
            with gzip.open(out, "at") as f, cf.ThreadPoolExecutor(a.workers) as ex:
                futs = {ex.submit(detail_one, kind, k, pacer): k for k in todo}
                for i, fu in enumerate(cf.as_completed(futs), 1):
                    k = futs[fu]
                    try:
                        rec = {"kode": k, "fetched": int(time.time()), **fu.result()}
                    except Exception as e:
                        log(f"detail fail {kind} {k}: {e}")
                        continue
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    f.flush()  # a kill then loses only the requests in flight
                    if i % 100 == 0:
                        log(f"details {kind} {y}: {i}/{len(todo)}")
