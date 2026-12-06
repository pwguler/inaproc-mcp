"""Repack the built dataset sorted and upload it to R2 bucket `inaproc` (Hive layout).

Layout in bucket `inaproc`:
  view=<view>/tahun=<year>/part-0.parquet          zstd, sorted
  csv/view=<view>/tahun=<year>/part-0.csv.gz       same rows, same order
  details/<year>/<file>                            detail tables as built
  raw/...                                          raw crawl dumps (already gzip)
  manifest.json

Rows are sorted by nama_instansi, then the satker name (nama_satuan_kerja, or nama_satker
where a RUP paged unit carries that instead), then kode if present, else kode_paket (realisasi)
or kode_rup (other views). DuckDB reads the local built Parquet and writes straight to R2 over
S3, so local files are only read and no staging copies take disk. Idempotent: an existing key is
skipped. Verification compares each Parquet object's row count with manifest.json, and each
uploaded file's size with its local source.

Run from the repo root: python crawler/uploader/repack_upload.py [--no-raw]
(needs duckdb + boto3). Honours INAPROC_DATA for the built files.
"""

import argparse
import json
import os
import sys
from pathlib import Path

import duckdb

from r2 import BUCKET, client

ROOT = Path(__file__).resolve().parent.parent.parent
DATA = Path(os.path.expanduser(os.environ.get("INAPROC_DATA", str(ROOT / "data"))))
# view key in R2 -> built local file stem
VIEWS = {"realisasi": "realisasi", "realisasi-rup": "realisasi_rup",
         "rup": "rup/rup_anggaran", "rup-kegiatan": "rup/rup_kegiatan"}
YEARS = range(2022, 2028)


def connect(s3):
    creds = s3._request_signer._credentials
    endpoint = s3.meta.endpoint_url.removeprefix("https://")
    con = duckdb.connect()
    con.execute("SET memory_limit='4GB'; SET threads=4; SET preserve_insertion_order=false;")
    con.execute(f"SET temp_directory='{ROOT / 'tmp' / 'duckdb'}'")
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute("CREATE SECRET r2 (TYPE s3, KEY_ID ?, SECRET ?, ENDPOINT ?, REGION 'auto', URL_STYLE 'path')",
                [creds.access_key, creds.secret_key, endpoint])
    return con


def order_by(con, src, view):
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{src}')").fetchall()]
    sat = [c for c in ("nama_satuan_kerja", "nama_satker") if c in cols]
    sat_expr = "coalesce(" + ", ".join(f"nullif({c}, '')" for c in sat) + ")" if len(sat) > 1 else sat[0]
    kode = "kode" if "kode" in cols else ("kode_paket" if view == "realisasi" else "kode_rup")
    assert "nama_instansi" in cols and kode in cols, (src, cols)
    return f"nama_instansi, {sat_expr}, {kode}"


def remote_sizes(s3):
    out = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET):
        out.update({o["Key"]: o["Size"] for o in page.get("Contents", [])})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-raw", action="store_true")
    a = ap.parse_args()
    (ROOT / "tmp" / "duckdb").mkdir(parents=True, exist_ok=True)
    s3 = client()
    con = connect(s3)
    manifest = json.loads((DATA / "manifest.json").read_text())
    remote = remote_sizes(s3)
    expected_rows = {}

    for view, stem in VIEWS.items():
        for y in YEARS:
            src = DATA / f"{stem}_{y}.parquet"
            if not src.exists():
                print(f"MISSING local {src}")
                continue
            pq_key = f"view={view}/tahun={y}/part-0.parquet"
            csv_key = f"csv/view={view}/tahun={y}/part-0.csv.gz"
            expected_rows[pq_key] = manifest["years"][str(y)][view]["rows_saved"]
            sel = f"SELECT * FROM read_parquet('{src}') ORDER BY {order_by(con, src, view)}"
            if pq_key not in remote:
                print(f"upload {pq_key}", flush=True)
                con.execute(f"COPY ({sel}) TO 's3://{BUCKET}/{pq_key}' (FORMAT parquet, COMPRESSION zstd)")
            if csv_key not in remote:
                print(f"upload {csv_key}", flush=True)
                con.execute(f"COPY ({sel}) TO 's3://{BUCKET}/{csv_key}' (FORMAT csv, HEADER, COMPRESSION gzip)")

    files = [(DATA / "manifest.json", "manifest.json")]
    files += [(p, f"details/{p.name.rsplit('_', 1)[1].split('.')[0]}/{p.name}")
              for p in sorted((DATA / "details").glob("*")) if p.name.endswith((".parquet", ".csv.gz"))]
    if not a.no_raw:
        files += [(p, "raw/" + p.relative_to(DATA / "raw").as_posix()) for p in sorted((DATA / "raw").rglob("*"))
                  if p.is_file() and not p.name.endswith((".part", ".tmp"))]
    for p, key in files:
        if remote.get(key) != p.stat().st_size or key == "manifest.json":
            s3.upload_file(str(p), BUCKET, key)

    # verify
    remote = remote_sizes(s3)
    bad = []
    for key, n in expected_rows.items():
        got = con.execute(f"SELECT count(*) FROM read_parquet('s3://{BUCKET}/{key}')").fetchone()[0]
        csv_key = "csv/" + key.replace("part-0.parquet", "part-0.csv.gz")
        if got != n or csv_key not in remote:
            bad.append((key, n, got, csv_key in remote))
    bad += [(k, p.stat().st_size, remote.get(k)) for p, k in files if remote.get(k) != p.stat().st_size]
    print(f"bucket {BUCKET}: {len(remote)} objects, {sum(remote.values()) / 1e9:.2f} GB; "
          f"{len(expected_rows)} view/year parquet row counts checked")
    for prefix in ("view=", "csv/", "details/", "raw/", "manifest.json"):
        ks = [k for k in remote if k.startswith(prefix)]
        print(f"  {prefix:<14} {len(ks):>6} objects {sum(remote[k] for k in ks) / 1e9:8.2f} GB")
    for b in bad:
        print("MISMATCH", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
