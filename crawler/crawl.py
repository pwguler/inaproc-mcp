#!/usr/bin/env python3
"""Crawl data.inaproc.id realisasi data. Resumable and idempotent.

  crawl.py lookups  [--years ...]                 filters, instansi lists, summaries
  crawl.py exports  [--years ...] [--views ...]   one export job per (view, year, jenis, instansi)
  crawl.py details  [--years ...] [--kinds ...]   per-package detail/jadwal/ekatalog/rup
                    [--targets CSV]               only these packages (jev/full/make_detail_targets.py)
  crawl.py build    [--years ...]                 parquet/csv + manifest.json
  crawl.py verify   [--years ...] [--n 5]         spot-check random rows against the live site

A partition counts as done when its .meta.json exists with rows == expected;
rerunning skips done partitions. --refresh re-fetches them.

Output goes to $INAPROC_DATA (default ./data at the repo root). Proxy pool: INAPROC_PROXIES.
"""

import argparse
import concurrent.futures as cf
import gzip
import json
import os
import random
import sys
import threading
import time
import zlib
from pathlib import Path

import inaproc
from inaproc import Client, Pacer, download_gz, log

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.path.expanduser(os.environ.get("INAPROC_DATA", str(ROOT / "data"))))
RAW = DATA / "raw"
YEARS = [2022, 2023, 2024, 2025, 2026, 2027]

VIEWS = {
    "realisasi": {
        "table": "/realisasi/table",
        "export": "/dashboard-api/realisasi/export",
        "jenis_param": "jenis",
        "extra": {},
        "table_body": {"searchKode": "", "searchKodeRup": "", "searchPaket": "", "searchPenyedia": "",
                       "kdPenyedia": "", "sortBy": "", "sortDir": "desc"},
    },
    "realisasi-rup": {
        "table": "/realisasi-rup/table",
        "export": "/dashboard-api/realisasi-rup/export",
        "jenis_param": "jenis_klpd",
        "extra": {"section": "detail"},
        "table_body": {"searchKodeRup": "", "searchPaket": "", "sortBy": "", "sortDir": "desc"},
    },
    "rup": {  # /rup default view (view_table=Anggaran, "paket")
        "table": "/rup/table",
        "export": "/dashboard-api/rup/export",
        "jenis_param": "jenis_klpd",
        "extra": {},
        "table_body": {"viewTable": "Anggaran", "searchRup": "", "searchPaket": "", "searchQ": "",
                       "sortBy": "", "sortDir": "desc"},
    },
    "rup-kegiatan": {  # /rup?view_table=Kegiatan
        "table": "/rup/table",
        "export": "/dashboard-api/rup/export",
        "jenis_param": "jenis_klpd",
        "extra": {"view_table": "Kegiatan"},
        "table_body": {"viewTable": "Kegiatan", "searchRup": "", "searchPaket": "", "searchQ": "",
                       "sortBy": "", "sortDir": "desc"},
    },
}
# flat output file stem and folder per view
OUT = {"realisasi": ("realisasi", ""), "realisasi-rup": ("realisasi_rup", ""),
       "rup": ("rup_anggaran", "rup"), "rup-kegiatan": ("rup_kegiatan", "rup")}


def wjson(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    tmp.rename(path)


def rjson(path):
    return json.loads(path.read_text())


# ---------------- lookups ----------------
def cmd_lookups(a):
    c = Client(Pacer(a.interval))
    L = RAW / "lookups"
    wjson(L / "jenis.json", c.get("/filter/jenis"))
    jenis = [j["kode"] for j in rjson(L / "jenis.json")["items"]]
    for y in a.years:
        for j in jenis:
            wjson(L / f"klpd_{y}_{j}.json", c.get("/filter/klpd", {"tahun": y, "jenis": j}))
        for f in ["sumber-transaksi", "sumber-dana", "metode-pengadaan", "status-paket"]:
            wjson(L / f"realisasi_filter_{f}_{y}.json", c.get(f"/realisasi/filters/{f}", {"tahun": y}))
        for f in ["sumber-dana", "metode-pengadaan", "tahapan-pengadaan", "status-rup", "atensi"]:
            wjson(L / f"realisasi-rup_filter_{f}_{y}.json", c.get(f"/realisasi-rup/filters/{f}", {"tahun": y}))
        wjson(L / f"realisasi_summary_{y}.json", c.get("/realisasi/summary", {"tahun": y}))
        wjson(L / f"realisasi_table_total_{y}.json", c.get("/realisasi/table", {"tahun": y}))
        wjson(L / f"realisasi-rup_summary_{y}.json", c.get("/realisasi-rup/summary", {"tahun": y}))
        wjson(L / f"realisasi-rup_table_total_{y}.json",
              c.get("/realisasi-rup/table", {"tahun": y, "section": "detail"}))
        src = rjson(L / f"realisasi_filter_sumber-transaksi_{y}.json")["items"]
        wjson(L / f"realisasi_summary_by_sumber_{y}.json",
              {s["kode"]: c.get("/realisasi/summary", {"tahun": y, "sumber": s["kode"]})["summary"] for s in src})
        log("lookups", y, "done")


# ---------------- exports ----------------
# Partitioning: a (view, year) is split top-down. A unit at or below PAGE_BELOW rows is read by
# paging the table (100 rows/request). A bigger jenis becomes one export job with all its instansi
# selected (--split jenis, default), or one unit per instansi (--split instansi), where an instansi
# above PAGE_BELOW_INSTANSI uses an export job and smaller ones are paged.
PAGE_BELOW = 50_000
PAGE_BELOW_INSTANSI = 500
_local = threading.local()


def client(pacer):
    if not hasattr(_local, "c"):
        _local.c = Client(pacer)
    return _local.c


def unit_params(view, y, j, inst):
    V = VIEWS[view]
    p = {"tahun": y, **V["extra"]}
    if j != "ALL":
        p[V["jenis_param"]] = j
    if inst == "ALLI":  # every instansi of this jenis, as the UI's multi-select sends it
        p["instansi"] = [it["kode"] for it in rjson(RAW / "lookups" / f"klpd_{y}_{j}.json")["items"]]
    elif inst != "ALL":
        p["instansi"] = inst
    return p


def count(c, view, y, j, inst):
    return c.get(VIEWS[view]["table"], {**unit_params(view, y, j, inst), "limit": 10})


def _was_split(view, y, j):
    p = RAW / "exports" / view / str(y) / f"{j}_ALLI.meta.json"
    return p.exists() and rjson(p).get("method") == "split"


def plan(c, view, y, split="jenis"):
    """Units [(jenis, instansi, expected_or_None)] for one view-year; saved as plan.json."""
    L = RAW / "lookups"
    total = count(c, view, y, "ALL", "ALL")["tableTotalRows"]
    units, info = [], {"view": view, "tahun": y, "year_total": total, "jenis_totals": {}}
    if total <= PAGE_BELOW:
        units.append(("ALL", "ALL", total))
    else:
        for j in [x["kode"] for x in rjson(L / "jenis.json")["items"]]:
            tj = count(c, view, y, j, "ALL")["tableTotalRows"]
            info["jenis_totals"][j] = tj
            if tj == 0:
                continue
            if tj <= PAGE_BELOW:
                units.append((j, "ALL", tj))
            elif split == "jenis" and not _was_split(view, y, j):
                units.append((j, "ALLI", tj))
            else:
                units += [(j, it["kode"], None) for it in rjson(L / f"klpd_{y}_{j}.json")["items"]]
        info["sum_jenis_totals"] = sum(info["jenis_totals"].values())
    info["units"] = [f"{j}_{i}" for j, i, _ in units]
    info["planned"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    wjson(RAW / "exports" / view / str(y) / "plan.json", info)
    log(f"plan {view} {y}: total={total} units={len(units)} jenis={info['jenis_totals']}")
    return units


def fetch_unit(view, y, j, inst, expected, pacer, refresh, tries=2):
    """Fetch one unit. Fallbacks for export jobs that freeze at the same row on every retry:
    a jenis job (inst == "ALLI") is split into per-instansi units; an instansi job is paged."""
    V = VIEWS[view]
    d = RAW / "exports" / view / str(y)
    key = f"{j}_{inst}"
    meta_p = d / f"{key}.meta.json"
    if meta_p.exists() and not refresh:
        m = rjson(meta_p)
        if m.get("method") == "split":
            return split_unit(view, y, j, pacer, refresh)
        if m.get("rows") == m.get("expected"):
            return m
    c = client(pacer)
    t = count(c, view, y, j, inst)
    expected = t["tableTotalRows"]
    meta = {"view": view, "tahun": y, "jenis": j, "instansi": inst, "expected": expected,
            "filters": t["filters"], "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    limit = PAGE_BELOW_INSTANSI if inst != "ALL" else PAGE_BELOW
    if expected == 0:
        methods = ["none"]
    elif expected <= limit:
        methods = ["page"]
    else:
        methods = ["export"] if inst == "ALLI" else ["export", "page"]
    d.mkdir(parents=True, exist_ok=True)
    ok = False
    for method in methods:
        meta["method"] = method
        for attempt in range(1, tries + 1):
            try:
                if method == "none":
                    rows = 0
                elif method == "page":
                    data, _ = c.page_all(V["table"], unit_params(view, y, j, inst), label=f"{view} {y} {key}")
                    tmp = d / f"{key}.jsonl.gz.part"
                    with gzip.open(tmp, "wt", encoding="utf-8") as f:
                        for r in data:
                            f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    tmp.rename(d / f"{key}.jsonl.gz")
                    (d / f"{key}.csv.gz").unlink(missing_ok=True)  # a failed export's file is superseded
                    rows = len(data)
                else:
                    job = c.start_export(V["export"], {"filters": t["filters"], "table": V["table_body"]})
                    meta["job_id"] = job.get("job_id")
                    url, prog = c.wait_export(job, timeout=900 + expected // 100, label=f"{view} {y} {key}")
                    rows = download_gz(url, d / f"{key}.csv.gz")
                    meta["job_progress_rows"] = prog.get("rows")
                meta.update(rows=rows, attempts=attempt, finished=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
                meta.pop("error", None)
                if rows != expected:
                    # live data can move while we read; re-read the total once before calling it a gap
                    meta["expected"] = expected = count(c, view, y, j, inst)["tableTotalRows"]
                ok = rows == expected
                if ok:
                    break
                log(f"MISMATCH {view} {y} {key}: rows={rows} expected={expected} ({method} try {attempt})")
            except Exception as e:
                meta.update(error=str(e)[:500], attempts=attempt)
                log(f"FAIL {view} {y} {key} {method} try {attempt}: {e}")
                time.sleep(30)
        if ok:
            break
        if method == "export" and len(methods) > 1:
            log(f"FALLBACK {view} {y} {key}: export failed, paging the table instead")
    if not ok and inst == "ALLI":
        meta["method"] = "split"
        wjson(meta_p, meta)
        log(f"FALLBACK {view} {y} {key}: jenis job failed, splitting per instansi")
        return split_unit(view, y, j, pacer, refresh)
    wjson(meta_p, meta)
    return meta


def split_unit(view, y, j, pacer, refresh):
    """Fetch jenis j as per-instansi units and point plan.json at them instead of j_ALLI."""
    d = RAW / "exports" / view / str(y)
    insts = [it["kode"] for it in rjson(RAW / "lookups" / f"klpd_{y}_{j}.json")["items"]]
    keys = [f"{j}_{i}" for i in insts]
    plan_p = d / "plan.json"
    info = rjson(plan_p)
    if f"{j}_ALLI" in info["units"]:
        pos = info["units"].index(f"{j}_ALLI")
        info["units"][pos:pos + 1] = keys
        info.setdefault("split_jenis", []).append(j)
        wjson(plan_p, info)
    rows = expected = 0
    for n, i in enumerate(insts, 1):
        m = fetch_unit(view, y, j, i, None, pacer, refresh)
        rows += m.get("rows") or 0
        expected += m.get("expected") or 0
        if m.get("expected"):
            ok = "ok" if m.get("rows") == m.get("expected") else "GAP"
            log(f"{view} {y} split {j} [{n}/{len(insts)}] {ok} {i} {m.get('method')} rows={m.get('rows')} expected={m.get('expected')}")
    return {"view": view, "tahun": y, "jenis": j, "instansi": "ALLI", "method": "split", "rows": rows, "expected": expected}


def cmd_exports(a):
    pacer = Pacer(a.interval)
    c = client(pacer)
    for view in a.views:
        for y in a.years:
            units = plan(c, view, y, a.split)
            done, n = 0, len(units)
            with cf.ThreadPoolExecutor(a.workers) as ex:
                futs = {ex.submit(fetch_unit, view, y, j, i, e, pacer, a.refresh): f"{j}_{i}" for j, i, e in units}
                for f in cf.as_completed(futs):
                    done += 1
                    try:
                        m = f.result()
                        if m.get("expected") or m.get("rows") != m.get("expected"):
                            ok = "ok" if m.get("rows") == m.get("expected") else "GAP"
                            log(f"{view} {y} [{done}/{n}] {ok} {futs[f]} {m.get('method')} "
                                f"rows={m.get('rows')} expected={m.get('expected')}")
                    except Exception as e:
                        log(f"{view} {y} [{done}/{n}] ERROR {futs[f]}: {e}")
            log(f"DONE {view} {y}")


def unit_files(view, year):
    """Data files of the current plan only (a re-plan may leave files from an older split)."""
    d = RAW / "exports" / view / str(year)
    if not (d / "plan.json").exists():
        return []
    out = []
    for key in rjson(d / "plan.json")["units"]:
        out += [p for p in (d / f"{key}.csv.gz", d / f"{key}.jsonl.gz") if p.exists()]
    return out


def read_unit(p):
    import csv
    with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
        if p.name.endswith(".jsonl.gz"):
            for line in f:
                yield {k: ("" if v is None else str(v)) for k, v in json.loads(line).items()}
        else:
            yield from csv.DictReader(f)


def iter_export_rows(view, year):
    for p in unit_files(view, year):
        yield from read_unit(p)


# ---------------- details ----------------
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


# ---------------- build ----------------
# Streams one view/year at a time: unit files are read in chunks and appended to a zstd Parquet
# file and a gzip CSV, so memory stays at one chunk. Disk is checked before each view/year.
NUMERIC = {"nilai_pagu", "total_nilai", "nilai_pdn", "nilai_umk", "nilai_pagu_perencanaan",
           "nilai_realisasi", "pagu"}
CHUNK = 500_000
MIN_FREE = 10 * 1024**3


def free_bytes():
    import shutil
    return shutil.disk_usage(DATA).free


def ensure_space(label, need):
    free = free_bytes()
    if free - need < MIN_FREE:
        msg = (f"- {time.strftime('%Y-%m-%d %H:%M')}: build stopped before {label}: free "
               f"{free / 1e9:.1f} GB, step needs ~{need / 1e9:.1f} GB, floor 10 GB.\n")
        with open(ROOT / "docs/decisions/crawler.md", "a") as f:
            f.write(msg)
        raise SystemExit(msg.strip())


def unit_columns(files):
    """Canonical column order: export CSV header first, extra keys from paged JSON after."""
    import csv
    cols = []
    for p in files:
        with gzip.open(p, "rt", encoding="utf-8", newline="") as f:
            first = next(csv.reader(f), []) if p.name.endswith(".csv.gz") else list(json.loads(f.readline() or "{}"))
        cols += [c for c in first if c not in cols]
    return cols


def unit_chunks(p, cols):
    import pandas as pd
    if p.name.endswith(".csv.gz"):
        chunks = pd.read_csv(p, dtype=str, keep_default_na=False, chunksize=CHUNK)
    else:
        chunks = [pd.DataFrame([json.loads(line) for line in gzip.open(p, "rt", encoding="utf-8")])]
    for df in chunks:
        df = df.reindex(columns=cols)
        for c in cols:
            if c in NUMERIC:
                df[c] = pd.to_numeric(df[c].replace("", None), errors="coerce").astype("float64")
            else:
                df[c] = df[c].map(lambda v: "" if v is None or (isinstance(v, float) and v != v) else str(v))
        yield df


def build_view_year(view, y, files, out_dir, name):
    """Stream units into <name>_<y>.parquet (zstd) + .csv.gz. Returns (rows, dup_rows, unique_kode)."""
    import numpy as np
    import pandas as pd
    import pyarrow as pa
    import pyarrow.parquet as pq

    cols = unit_columns(files)
    key = next(c for c in ("kode_paket", "kode_rup", "kode") if c in cols)
    schema = pa.schema([(c, pa.float64() if c in NUMERIC else pa.string()) for c in cols])
    pq_tmp, csv_tmp = out_dir / f"{name}_{y}.parquet.part", out_dir / f"{name}_{y}.csv.gz.part"
    row_h, key_h, rows = [], [], 0
    with pq.ParquetWriter(pq_tmp, schema, compression="zstd") as w, gzip.open(csv_tmp, "wt", encoding="utf-8", newline="") as fc:
        header = True
        for p in files:
            for df in unit_chunks(p, cols):
                w.write_table(pa.Table.from_pandas(df, schema=schema, preserve_index=False))
                df.to_csv(fc, index=False, header=header)
                header = False
                row_h.append(pd.util.hash_pandas_object(df, index=False).to_numpy())
                key_h.append(pd.util.hash_pandas_object(df[key], index=False).to_numpy())
                rows += len(df)
    pq_tmp.rename(out_dir / f"{name}_{y}.parquet")
    csv_tmp.rename(out_dir / f"{name}_{y}.csv.gz")
    rh = np.concatenate(row_h) if row_h else np.array([], dtype="uint64")
    kh = np.concatenate(key_h) if key_h else np.array([], dtype="uint64")
    return rows, int(len(rh) - len(np.unique(rh))), int(len(np.unique(kh)))


def cmd_build(a):
    L = RAW / "lookups"
    manifest_p = DATA / "manifest.json"
    manifest = rjson(manifest_p) if manifest_p.exists() else {"years": {}}
    manifest["source"] = "https://data.inaproc.id (public dashboard API, anonymous)"
    for y in a.years:
        ym = manifest["years"].setdefault(str(y), {})
        for view in ([] if a.details_only else a.views):
            d = RAW / "exports" / view / str(y)
            if not (d / "plan.json").exists():
                continue
            plan_info = rjson(d / "plan.json")
            metas = [rjson(d / f"{k}.meta.json") if (d / f"{k}.meta.json").exists()
                     else {"jenis": k, "instansi": None, "expected": None, "rows": None, "error": "not fetched"}
                     for k in plan_info["units"]]
            files = unit_files(view, y)
            name, sub = OUT[view]
            out_dir = DATA / sub
            out_dir.mkdir(parents=True, exist_ok=True)
            # outputs are about 2x the gzip raw (zstd parquet + gzip csv), plus the .part copies
            ensure_space(f"{view} {y}", 3 * sum(p.stat().st_size for p in files))
            t0 = time.time()
            rows, dup, uniq = build_view_year(view, y, files, out_dir, name) if files else (0, 0, 0)
            if view == "realisasi":
                site_total = rjson(L / f"realisasi_summary_{y}.json")["summary"]["jumlah_paket"]
            elif view == "realisasi-rup":
                site_total = rjson(L / f"realisasi-rup_table_total_{y}.json")["tableTotalRows"]
            else:
                site_total = plan_info["year_total"]
            gaps = [{k: m.get(k) for k in ("jenis", "instansi", "expected", "rows", "error")}
                    for m in metas if m.get("rows") != m.get("expected")]
            ym[view] = {
                "site_reported_total": site_total,
                "plan_year_total": plan_info["year_total"],
                "plan_jenis_totals": plan_info.get("jenis_totals"),
                "sum_partition_expected": sum(m.get("expected") or 0 for m in metas),
                "rows_saved": rows,
                "duplicate_rows": dup,
                "unique_key": uniq,
                "partitions": len(metas),
                "partitions_with_gap": gaps,
                "first_partition_started": min((m["started"] for m in metas if m.get("started")), default=None),
                "last_partition_finished": max((m.get("finished") or "" for m in metas), default=None),
                "built": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "files": [f"{sub + '/' if sub else ''}{name}_{y}.{ext}" for ext in ("parquet", "csv.gz")] if rows else [],
            }
            manifest["generated"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            wjson(manifest_p, manifest)  # after every view/year, so a stop keeps what was built
            log(f"build {view} {y}: {rows:,} rows (site {site_total:,}) dup={dup} {time.time() - t0:.0f}s "
                f"free={free_bytes() / 1e9:.1f}GB")
        for kind in DETAIL_KINDS:
            p = RAW / "details" / kind / f"{y}.jsonl.gz"
            if not p.exists():
                continue
            recs = []
            try:
                with gzip.open(p, "rt") as f:
                    for line in f:
                        try:
                            recs.append(json.loads(line))
                        except Exception:
                            pass  # truncated last line after a kill
            except EOFError:
                pass  # file still being appended by a running details crawl
            write_detail_tables(kind, y, recs)
            ym.setdefault("details", {})[kind] = {
                "packages_fetched": len({r["kode"] for r in recs}),
                "with_detail": sum(1 for r in recs if has_detail(r)),
            }
            wjson(manifest_p, manifest)


def write_detail_tables(kind, y, recs):
    import pandas as pd

    D = DATA / "details"
    D.mkdir(exist_ok=True)
    if kind == "ekatalog":
        pes, bar, rup = [], [], []
        for r in recs:
            det = (r.get("ekatalog") or {}).get("detail")
            if not det:
                continue
            p = dict(det.get("pesanan") or {})
            for x in p.pop("data_rup", None) or []:
                rup.append({"kode_paket": r["kode"], **x})
            pes.append({"kode_paket": r["kode"], **p})
            for x in det.get("barang") or []:
                bar.append({"kode_paket": r["kode"], **x})
            for k, v in det.items():
                if k not in ("pesanan", "barang"):
                    pes[-1][k] = v
        tables = {"ekatalog_pesanan": pes, "ekatalog_barang": bar, "ekatalog_rup": rup}
    elif kind == "rup":  # lokasi and jenisPengadaan stay in the raw JSONL only
        det, dana = [], []
        for r in recs:
            x = r.get("rup") or {}
            if x.get("main"):
                det.append({"kode_rup": r["kode"], "kind": x.get("kind"), **x["main"]})
            for d in x.get("sumberDana") or []:
                dana.append({"kode_rup": r["kode"], **d})
        tables = {"rup_detail": det, "rup_sumber_dana": dana}
    else:
        det, jad = [], []
        for r in recs:
            d = (r.get("detail") or {}).get("detail")
            if d:
                det.append({"kode_paket": r["kode"], **d})
            for i, x in enumerate((r.get("jadwal") or {}).get("jadwal") or []):
                jad.append({"kode_paket": r["kode"], "urutan": i + 1, **x})
        tables = {f"{kind}_detail": det, f"{kind}_jadwal": jad}
    for name, rows in tables.items():
        if not rows:
            continue
        df = pd.DataFrame(rows)
        for c in df.columns:  # nested values as JSON text; mixed types as str so parquet has one type
            if df[c].map(lambda v: isinstance(v, (list, dict))).any():
                df[c] = df[c].map(lambda v: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
            if df[c].map(type).nunique() > 1:
                df[c] = df[c].map(lambda v: None if v is None else str(v))
        df.to_parquet(D / f"{name}_{y}.parquet", index=False, compression="zstd")
        df.to_csv(D / f"{name}_{y}.csv.gz", index=False, compression="gzip")


# ---------------- verify ----------------
VERIFY = {  # view -> (table params besides tahun, search param, key column)
    "realisasi": ({}, "search_kode", "kode_paket"),
    "realisasi-rup": ({"section": "detail"}, "search_kode_rup", "kode_rup"),
    "rup": ({}, "search_rup", "kode_rup"),
    "rup-kegiatan": ({"view_table": "Kegiatan"}, "search_rup", "kode_rup"),
}


def cmd_verify(a):
    """Pick random saved rows per view and compare them with the live table found by their code."""
    import pyarrow.parquet as pq

    c = Client(Pacer(a.interval))
    rng = random.Random(a.seed)
    results = []
    for view in a.views:
        extra, search, key = VERIFY[view]
        name, sub = OUT[view]
        years = [y for y in a.years if (DATA / sub / f"{name}_{y}.parquet").exists()]
        for _ in range(a.n):
            y = rng.choice(years)
            pf = pq.ParquetFile(DATA / sub / f"{name}_{y}.parquet")  # one row group, not the whole year
            rg = pf.read_row_group(rng.randrange(pf.num_row_groups)).to_pandas()
            row = rg.iloc[rng.randrange(len(rg))].to_dict()
            live = c.get(table_of(view), {"tahun": y, **extra, search: row[key], "limit": 100})["tableRows"]
            match = [r for r in live if str(r.get(key)) == str(row[key])]
            diffs = {}
            if match:
                best = min(match, key=lambda m: len(_diff(row, m)))  # a code can repeat (e.g. multiple realisasi per RUP)
                diffs = _diff(row, best)
            results.append({"view": view, "tahun": y, key: row[key], "nama_paket": row.get("nama_paket"),
                            "found_live": bool(match), "live_matches": len(match), "diffs": diffs})
            log(results[-1])
    wjson(DATA / "spot_check.json", results)


def table_of(view):
    return VIEWS[view]["table"]


def _diff(saved, live):
    out = {}
    for k, v in live.items():
        if k not in saved:
            continue
        sv = saved[k]
        if isinstance(v, (int, float)) and sv not in (None, ""):
            same = abs(float(sv) - float(v)) < 0.01
        else:
            same = str("" if sv is None else sv) == str("" if v is None else v)
        if not same:
            out[k] = {"saved": None if sv is None else str(sv), "live": v}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["lookups", "exports", "details", "build", "verify"])
    ap.add_argument("--years", type=int, nargs="+", default=YEARS)
    ap.add_argument("--views", nargs="+", default=list(VIEWS), choices=list(VIEWS))
    ap.add_argument("--kinds", nargs="+", default=["tender"], choices=list(DETAIL_KINDS))
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--interval", type=float, default=1.0, help="min seconds between API requests (global)")
    ap.add_argument("--sample", type=int, default=0, help="details: cap packages per year/kind (0 = all)")
    ap.add_argument("--targets", default=None, help="details: CSV source,tahun,kode,sumber of the packages to fetch")
    ap.add_argument("--refresh", action="store_true", help="exports: re-fetch partitions already done")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--details-only", action="store_true", help="build: only the detail tables")
    ap.add_argument("--split", choices=["jenis", "instansi"], default="jenis",
                    help="exports: one job per big jenis (all instansi selected) or per instansi")
    ap.add_argument("--proxy", default=None, help="pin to the INAPROC_PROXIES proxy whose host ends with this, e.g. 1.24")
    ap.add_argument("--seed", type=int, default=20261119)
    a = ap.parse_args()
    if a.proxy:
        inaproc.use_proxy(a.proxy)
    {"lookups": cmd_lookups, "exports": cmd_exports, "details": cmd_details,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
