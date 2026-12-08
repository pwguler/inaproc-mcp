"""Self-check for details --targets routing, raw-file repair and the RUP detail tables.
Run from the repo root: python -m crawler.test_details"""
import gzip
import json
import tempfile
from pathlib import Path

import pandas as pd

from crawler.build import write_detail_tables
from crawler.details import has_detail, load_targets, seen_kodes, target_kodes

PROBE = json.loads((Path(__file__).resolve().parent / "fixtures" / "rup_detail_probe.json").read_text())

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    (tmp / "t.csv").write_text("source,tahun,kode,sumber\n"
                               "realisasi,2024,11,Tender\nrealisasi,2024,12,Non Tender\n"
                               "realisasi,2024,01JK4GXX,E-Katalog Versi 6.0\nrealisasi,2025,13,Tender\n"
                               "rup,2024,48106334,\n")
    t = load_targets(tmp / "t.csv")
    assert target_kodes(t, "tender", 2024) == {"11"}
    assert target_kodes(t, "ekatalog", 2024) == {"01JK4GXX"}
    assert target_kodes(t, "rup", 2024) == {"48106334"}
    assert target_kodes(t, "rup", 2023) == set()

    # a run killed mid-write leaves its last gzip member without a trailer, plus a partial line
    p = tmp / "k.jsonl.gz"
    with gzip.open(p, "at") as f:
        f.write(json.dumps({"kode": "a"}) + "\n")
    f = gzip.open(p, "at")
    f.write(json.dumps({"kode": "b"}) + "\n")
    f.write('{"kode": "c", "x": ')
    f.flush()
    cut = p.read_bytes()
    f.close()
    p.write_bytes(cut)
    assert seen_kodes(p) == {"a", "b"}
    with gzip.open(p, "at") as f:
        f.write(json.dumps({"kode": "d"}) + "\n")
    assert [json.loads(line)["kode"] for line in gzip.open(p, "rt")] == ["a", "b", "d"]
    assert seen_kodes(tmp / "missing.jsonl.gz") == set()

    recs = [{"kode": "48106334", "fetched": 0, "rup": PROBE["48106334|Penyedia"]},
            {"kode": "1", "fetched": 0, "rup": {"main": None, "sumberDana": []}}]
    write_detail_tables("rup", 2024, recs, tmp / "details")
    det = pd.read_parquet(tmp / "details" / "rup_detail_2024.parquet")
    assert det["kode_rup"].tolist() == ["48106334"]
    assert det.loc[0, "jadwal_pelaksanaan_kontrak_mulai"] == "Maret 2024"
    assert det.loc[0, "jadwal_pelaksanaan_kontrak_akhir"] == "Desember 2024"
    assert det.loc[0, "kind"] == "Paket Penyedia"
    dana = pd.read_parquet(tmp / "details" / "rup_sumber_dana_2024.parquet")
    assert set(dana["kode_rup"]) == {"48106334"} and dana["pagu"].sum() == 650_000_000_000
    assert has_detail(recs[0]) and not has_detail(recs[1])
print("ok")
