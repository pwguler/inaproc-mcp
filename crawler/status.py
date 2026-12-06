#!/usr/bin/env python3
"""Progress per view/year from plan.json + .meta.json files: units done, rows saved vs site total."""

import json
import os
from pathlib import Path

DATA = Path(os.path.expanduser(os.environ.get(
    "INAPROC_DATA", str(Path(__file__).resolve().parent.parent / "data"))))
EXP = DATA / "raw" / "exports"

# Display labels only: which proxy slice and which background terminal ran each view.
PROXY = {v: os.environ.get("INAPROC_PROXY_LABEL", "-") for v in
         ("realisasi", "realisasi-rup", "rup", "rup-kegiatan")}
TERM = {"realisasi": "crawl-realisasi-", "realisasi-rup": "crawl-realisasi-", "rup": "crawl-rup-", "rup-kegiatan": "crawl-rup-"}
print(f"{'proxy':<7}{'terminal':<22}{'view':<14}{'year':>6}{'units':>12}{'gaps':>6}{'rows saved':>14}{'site total':>14}{'pct':>7}")
for view in ["realisasi", "realisasi-rup", "rup", "rup-kegiatan"]:
    for y in range(2022, 2028):
        d = EXP / view / str(y)
        if not (d / "plan.json").exists():
            print(f"{PROXY[view]:<7}{TERM[view] + str(y):<22}{view:<14}{y:>6}{'not planned':>12}")
            continue
        plan = json.loads((d / "plan.json").read_text())
        done = gaps = rows = 0
        for k in plan["units"]:
            p = d / f"{k}.meta.json"
            if p.exists():
                m = json.loads(p.read_text())
                rows += m.get("rows") or 0
                if m.get("rows") == m.get("expected"):
                    done += 1
                else:
                    gaps += 1
        total = plan["year_total"]
        pct = 100 * rows / total if total else 100
        print(f"{PROXY[view]:<7}{TERM[view] + str(y):<22}{view:<14}{y:>6}{str(done) + '/' + str(len(plan['units'])):>12}{gaps:>6}{rows:>14,}{total:>14,}{pct:>6.1f}%")
