"""Proxy pool for the crawl, read from the environment.

data.inaproc.id sits behind Cloudflare, which blocks many datacenter IPs, so the crawl was run through
residential proxies. `INAPROC_PROXIES` holds one or more proxy URLs, comma- or newline-separated.
Unset means direct connections, which may be blocked.

The crawler addresses a proxy by the tail of its hostname, so the URL itself never lands in a log.
"""

import itertools
import os
import time
from urllib.parse import urlparse

_counter = itertools.count()


def candidates():
    """Every configured proxy URL, in order."""
    raw = os.environ.get("INAPROC_PROXIES", "").replace("\n", ",")
    return [p.strip() for p in raw.split(",") if p.strip()]


def active():
    """The proxy to use now: round robin over the pool, or None when none is configured."""
    pool = candidates()
    if not pool:
        return None
    url = pool[next(_counter) % len(pool)]
    return {"http": url, "https": url}


def by_tail(tail):
    """The proxy whose hostname ends with `tail`, or exit when the pool has none."""
    for url in candidates():
        if (urlparse(url).hostname or "").endswith(tail):
            return {"http": url, "https": url}
    raise SystemExit(f"INAPROC_PROXIES has no proxy whose host ends with {tail}")
