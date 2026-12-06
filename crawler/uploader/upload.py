"""Upload the finished dataset in ../data to R2 bucket `inaproc`, then verify sizes.

Layout (keys in bucket `inaproc`):
  manifest.json, spot_check.json
  <view>/<year>/<file>       view in realisasi, realisasi-rup, rup-anggaran, rup-kegiatan
  details/<year>/<file>      tender detail/jadwal, ekatalog pesanan/barang/rup
  raw/...                    raw dumps as crawled (already gzip)

Idempotent: an object whose size already matches the local file is skipped.
Run: python upload.py [--no-raw]   (from this folder, with the repo's venv)
"""

import argparse
import os
import re
import sys
from pathlib import Path

from boto3.s3.transfer import TransferConfig

from r2 import BUCKET, client

DATA = Path(os.path.expanduser(os.environ.get(
    "INAPROC_DATA", str(Path(__file__).resolve().parent.parent.parent / "data"))))
VIEW_OF = {"realisasi": "realisasi", "realisasi_rup": "realisasi-rup",
           "rup_anggaran": "rup-anggaran", "rup_kegiatan": "rup-kegiatan"}


def plan(include_raw):
    out = []
    for name in ("manifest.json", "spot_check.json"):
        if (DATA / name).exists():
            out.append((DATA / name, name))
    for p in sorted(f for d in (DATA, DATA / "rup") for ext in ("*.parquet", "*.csv.gz") for f in d.glob(ext)):
        m = re.fullmatch(r"(.+)_(\d{4})\.(parquet|csv\.gz)", p.name)
        out.append((p, f"{VIEW_OF[m.group(1)]}/{m.group(2)}/{p.name}"))
    for p in sorted(f for ext in ("*.parquet", "*.csv.gz") for f in (DATA / "details").glob(ext)):
        y = re.search(r"_(\d{4})\.", p.name).group(1)
        out.append((p, f"details/{y}/{p.name}"))
    if include_raw:
        out += [(p, "raw/" + p.relative_to(DATA / "raw").as_posix())
                for p in sorted((DATA / "raw").rglob("*")) if p.is_file() and not p.name.endswith((".part", ".tmp"))]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-raw", action="store_true")
    a = ap.parse_args()
    s3 = client()
    remote = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET):
        remote.update({o["Key"]: o["Size"] for o in page.get("Contents", [])})
    cfg = TransferConfig(multipart_threshold=64 << 20, multipart_chunksize=64 << 20, max_concurrency=8)
    items = plan(not a.no_raw)
    for i, (p, key) in enumerate(items, 1):
        size = p.stat().st_size
        if remote.get(key) == size:
            continue
        print(f"[{i}/{len(items)}] {key} {size / 1e6:.1f} MB", flush=True)
        s3.upload_file(str(p), BUCKET, key, Config=cfg)
    # verify: every planned key present with the local size
    remote = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET):
        remote.update({o["Key"]: o["Size"] for o in page.get("Contents", [])})
    bad = [(k, p.stat().st_size, remote.get(k)) for p, k in items if remote.get(k) != p.stat().st_size]
    total = sum(p.stat().st_size for p, _ in items)
    print(f"verified {len(items) - len(bad)}/{len(items)} objects, {total / 1e9:.2f} GB; "
          f"bucket holds {len(remote)} objects, {sum(remote.values()) / 1e9:.2f} GB")
    for b in bad:
        print("MISMATCH", b)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
