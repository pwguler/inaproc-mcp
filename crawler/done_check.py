"""Done check: every built file opens in pandas and its row count matches manifest.json.

Writes done_check.json next to the data and prints one line per file. Honours INAPROC_DATA.
"""

import json
import os
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

DATA = Path(os.path.expanduser(os.environ.get(
    "INAPROC_DATA", str(Path(__file__).resolve().parent.parent / "data"))))
m = json.loads((DATA / "manifest.json").read_text())
out, bad = [], 0
for y, ym in sorted(m["years"].items()):
    for view in ("realisasi", "realisasi-rup", "rup", "rup-kegiatan"):
        v = ym.get(view)
        if not v:
            print(f"{y} {view}: MISSING from manifest")
            bad += 1
            continue
        pqf, csvf = (DATA / f for f in v["files"])
        pf = pq.ParquetFile(pqf)
        pq_rows = pf.metadata.num_rows
        sample = pf.read_row_group(0).to_pandas()  # opens in pandas
        csv_rows = sum(len(c) for c in pd.read_csv(csvf, dtype=str, keep_default_na=False, chunksize=1_000_000))
        ok = pq_rows == csv_rows == v["rows_saved"] == v["sum_partition_expected"] and not v["partitions_with_gap"]
        site_ok = v["rows_saved"] == v["site_reported_total"]
        rec = {"tahun": y, "view": view, "site_total": v["site_reported_total"], "rows_saved": v["rows_saved"],
               "parquet_rows": pq_rows, "csv_rows": csv_rows, "sum_partition_expected": v["sum_partition_expected"],
               "partition_gaps": len(v["partitions_with_gap"]), "duplicate_rows": v["duplicate_rows"],
               "columns": list(sample.columns), "files_consistent": ok, "equals_site_total": site_ok}
        out.append(rec)
        bad += not ok
        print(f"{y} {view:<14} site={v['site_reported_total']:>11,} saved={v['rows_saved']:>11,} "
              f"parquet={pq_rows:>11,} csv={csv_rows:>11,} gaps={len(v['partitions_with_gap'])} "
              f"dup={v['duplicate_rows']} {'OK' if ok else 'FAIL'}{'' if site_ok else ' (short of site total)'}",
              flush=True)
for f in sorted((DATA / "details").glob("*")):
    df = pd.read_parquet(f) if f.suffix == ".parquet" else pd.read_csv(f, dtype=str)
    out.append({"details_file": f.name, "rows": len(df)})
    print(f"details {f.name}: {len(df):,} rows", flush=True)
(DATA / "done_check.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
print("FAILED:", bad)
sys.exit(1 if bad else 0)
