"""Paths, views and shared helpers of the crawl."""

import json
import os
import threading
from pathlib import Path

from .inaproc import Client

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


_local = threading.local()


def client(pacer):
    if not hasattr(_local, "c"):
        _local.c = Client(pacer)
    return _local.c
