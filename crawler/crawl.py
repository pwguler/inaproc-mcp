"""Crawl data.inaproc.id realisasi data. Resumable and idempotent. Run from the repo root:

  python -m crawler.crawl <command> [options]

  lookups  [--years ...]                 filters, instansi lists, summaries
  exports  [--years ...] [--views ...]   one export job per (view, year, jenis, instansi)
  details  [--years ...] [--kinds ...]   per-package detail/jadwal/ekatalog/rup
           [--targets CSV]               only these packages (jev/make_detail_targets.py)
  build    [--years ...]                 parquet/csv + manifest.json
  verify   [--years ...] [--n 5]         spot-check random rows against the live site

A partition counts as done when its .meta.json exists with rows == expected;
rerunning skips done partitions. --refresh re-fetches them.

Output goes to $INAPROC_DATA (default ./data at the repo root). Proxy pool: INAPROC_PROXIES.
"""

import argparse
import sys

from . import inaproc
from .build import cmd_build
from .common import VIEWS, YEARS
from .details import DETAIL_KINDS, cmd_details
from .exports import cmd_exports
from .lookups import cmd_lookups
from .verify import cmd_verify


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["lookups", "exports", "details", "build", "verify"])
    ap.add_argument("--years", type=int, nargs="+", default=YEARS)
    ap.add_argument("--views", nargs="+", default=list(VIEWS), choices=list(VIEWS))
    ap.add_argument("--kinds", nargs="+", default=["tender"], choices=list(DETAIL_KINDS))
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--interval", type=float, default=1.0, help="min seconds between API requests (global)")
    ap.add_argument("--sample", type=int, default=0, help="details: cap packages per year/kind (0 = all)")
    ap.add_argument("--targets", default=None, help="details: CSV source,tahun,kode,sumber of the packages to fetch")
    ap.add_argument("--refresh", action="store_true", help="exports: re-fetch partitions already done")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--details-only", action="store_true", help="build: only the detail tables")
    ap.add_argument("--split", choices=["jenis", "instansi"], default="jenis",
                    help="exports: one job per big jenis (all instansi selected) or per instansi")
    ap.add_argument("--proxy", default=None, help="pin to the INAPROC_PROXIES proxy whose host ends with this, e.g. 1.24")
    ap.add_argument("--seed", type=int, default=20261119)
    a = ap.parse_args()
    if a.proxy:
        inaproc.use_proxy(a.proxy)
    {"lookups": cmd_lookups, "exports": cmd_exports, "details": cmd_details,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
