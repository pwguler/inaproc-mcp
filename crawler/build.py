"""`build`: stream raw units into Parquet + CSV per view/year, detail tables, and manifest.json."""

import gzip
import json
import time

from .common import DATA, OUT, RAW, ROOT, rjson, wjson
from .details import DETAIL_KINDS, has_detail
from .exports import unit_files
from .inaproc import log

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
            write_detail_tables(kind, y, recs, DATA / "details")
            ym.setdefault("details", {})[kind] = {
                "packages_fetched": len({r["kode"] for r in recs}),
                "with_detail": sum(1 for r in recs if has_detail(r)),
            }
            wjson(manifest_p, manifest)


def write_detail_tables(kind, y, recs, out_dir):
    import pandas as pd

    out_dir.mkdir(exist_ok=True)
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
        df.to_parquet(out_dir / f"{name}_{y}.parquet", index=False, compression="zstd")
        df.to_csv(out_dir / f"{name}_{y}.csv.gz", index=False, compression="gzip")
