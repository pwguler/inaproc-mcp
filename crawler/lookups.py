"""`lookups`: filters, instansi lists and summaries per year."""

from .common import RAW, rjson, wjson
from .inaproc import Client, Pacer, log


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
