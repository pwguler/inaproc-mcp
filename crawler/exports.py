"""`exports`: plan the units of a (view, year), fetch each by paging or an export job, read them back."""

import concurrent.futures as cf
import gzip
import json
import time

from .common import RAW, VIEWS, client, rjson, wjson
from .inaproc import Pacer, download_gz, log

# Partitioning: a (view, year) is split top-down. A unit at or below PAGE_BELOW rows is read by
# paging the table (100 rows/request). A bigger jenis becomes one export job with all its instansi
# selected (--split jenis, default), or one unit per instansi (--split instansi), where an instansi
# above PAGE_BELOW_INSTANSI uses an export job and smaller ones are paged.
PAGE_BELOW = 50_000
PAGE_BELOW_INSTANSI = 500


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
