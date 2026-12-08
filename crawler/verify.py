"""`verify`: spot-check random saved rows against the live table."""

import random

from .common import DATA, OUT, VIEWS, wjson
from .inaproc import Client, Pacer, log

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
