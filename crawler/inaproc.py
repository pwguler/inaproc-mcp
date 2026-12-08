"""Client for data.inaproc.id's public dashboard API.

What an anonymous browser does, reproduced:
- every /dashboard-api call carries x-request-time (ms) and
  x-secret = base64(reversed(x-request-time));
- exports: POST /dashboard-api/export/signature {path, body} returns x-auth-* headers,
  POST <path> with them starts an async job, /export/<id>/events (SSE) reports
  progress and finally a GCS signed download URL.
Cloudflare blocks many datacenter IPs, so API traffic can go through the proxies in `INAPROC_PROXIES`
(see `proxy.py`); with none set it connects directly.
"""

import base64
import csv
import gzip
import json
import random
import sys
import threading
import time

from curl_cffi import requests as creq

from . import proxy

BASE = "https://data.inaproc.id"
API = BASE + "/dashboard-api"
IDENTITIES = ["chrome", "safari18_0", "chrome131"]
RETRY_STATUS = {403, 429, 500, 502, 503, 504}

csv.field_size_limit(1 << 30)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


class Pacer:
    """Global min interval between API requests, shared by all threads."""

    def __init__(self, interval):
        self.interval = interval
        self.lock = threading.Lock()
        self.next_at = 0.0

    def wait(self):
        with self.lock:
            now = time.time()
            if now < self.next_at:
                time.sleep(self.next_at - now)
            self.next_at = max(now, self.next_at) + self.interval

    def penalize(self, seconds):
        with self.lock:
            self.next_at = max(self.next_at, time.time() + seconds)


# Pinned proxy map, or None to take the next one from the pool on every new session.
PROXY = None  # set via use_proxy()


def use_proxy(tail):
    """Pin all clients to the proxy whose hostname ends with `tail` (e.g. '1.24')."""
    global PROXY
    PROXY = proxy.by_tail(tail)


class Client:
    def __init__(self, pacer):
        self.pacer = pacer
        self.ident = random.randrange(len(IDENTITIES))
        self._new_session()

    def _new_session(self):
        self.s = creq.Session(impersonate=IDENTITIES[self.ident], proxies=PROXY or proxy.active(), timeout=120)
        try:  # page visit sets the cookies a browser would have
            self.s.get(BASE + "/realisasi")
        except Exception as e:
            log("warm-up failed:", type(e).__name__)

    def rotate(self):
        self.ident = (self.ident + 1) % len(IDENTITIES)
        self._new_session()

    @staticmethod
    def sign(extra=None):
        t = str(int(time.time() * 1000))
        h = {"Accept": "application/json", "Origin": BASE, "Referer": BASE + "/realisasi",
             "x-request-time": t, "x-secret": base64.b64encode(t[::-1].encode()).decode()}
        h.update(extra or {})
        return h

    def request(self, method, path, params=None, body=None, headers=None, tries=12):
        url = path if path.startswith("http") else API + path
        delay = 10
        for attempt in range(tries):
            self.pacer.wait()
            try:
                r = self.s.request(method, url, params=params, data=body,
                                   headers=self.sign(headers))
                if r.status_code not in RETRY_STATUS:
                    if r.status_code >= 400:
                        raise RuntimeError(f"HTTP {r.status_code} {path}: {r.text[:200]}")
                    return r.json()
                err = f"HTTP {r.status_code}"
                if r.status_code == 429:  # per-IP limit; the server says how long to wait
                    wait = int(r.headers.get("retry-after") or delay) + 2
                    log(f"429 {path}: waiting Retry-After {wait}s")
                    self.pacer.penalize(wait)
                    time.sleep(wait)
                    continue
            except RuntimeError:
                raise
            except Exception as e:
                err = type(e).__name__
            log(f"retry {attempt + 1}/{tries} {path}: {err}; sleep {delay}s, rotate identity")
            self.pacer.penalize(delay)
            time.sleep(delay)
            delay = min(delay * 2, 300)
            self.rotate()
        raise RuntimeError(f"gave up on {path}")

    def get(self, path, params=None):
        return self.request("GET", path, params=params)

    def post(self, path, obj, headers=None):
        return self.request("POST", path, body=json.dumps(obj, separators=(",", ":")),
                            headers={"Content-Type": "application/json", **(headers or {})})

    # ---- export ----
    def start_export(self, path, body):
        """path like /dashboard-api/realisasi/export; returns job data dict."""
        raw = json.dumps(body, separators=(",", ":"))
        sig = self.post("/export/signature", {"path": path, "body": raw})["headers"]
        res = self.request("POST", BASE + path, body=raw,
                           headers={"Content-Type": "application/json",
                                    "Accept": "text/csv, application/json", **sig})
        if not res.get("success"):
            raise RuntimeError(f"export refused: {res}")
        return res["data"]

    def wait_export(self, job, timeout, label="", stall=300):
        """Follow SSE, reconnecting on stream resets. Returns (download_url, last_progress).

        Raises after `timeout` seconds, or after `stall` seconds without row progress (a server job
        froze at 112k rows on 2026-11-19 while a fresh job for the same filters ran fine); a stalled
        job is cancelled so the caller's retry starts a new one.
        """
        t0, progress, last_log = time.time(), {}, time.time()
        last_rows, moved_at = None, time.time()
        log(f"export {label} job {job.get('job_id')}")
        while time.time() - t0 < timeout:
            if time.time() - moved_at > stall:
                if job.get("cancel_url"):
                    try:
                        self.request("POST", BASE + job["cancel_url"], tries=2)
                    except Exception as e:
                        log(f"cancel failed: {e}")
                raise RuntimeError(f"export stalled at rows={last_rows} for {stall}s; cancelled")
            self.pacer.wait()
            try:
                r = self.s.get(BASE + job["events_url"], headers=self.sign({"Accept": "text/event-stream"}),
                               stream=True, timeout=900)
                if r.status_code != 200:
                    raise RuntimeError(f"events HTTP {r.status_code}")
                event = None
                for line in r.iter_lines():
                    line = line.decode("utf-8", "replace")
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        data = json.loads(line[5:])
                        if event == "progress":
                            progress = data.get("progress") or progress
                            if progress.get("rows") != last_rows:
                                last_rows, moved_at = progress.get("rows"), time.time()
                            if time.time() - last_log > 60:
                                log(f"export {label} rows={progress.get('rows')} {time.time() - t0:.0f}s")
                                last_log = time.time()
                            if time.time() - t0 > timeout or time.time() - moved_at > stall:
                                break
                        elif event == "ready":
                            r.close()
                            return data["download_url"], progress
                        elif event == "error":
                            r.close()
                            raise RuntimeError(f"export job error: {data}")
                r.close()
            except RuntimeError as e:
                if "export job error" in str(e):
                    raise
                log("events:", e)
                time.sleep(10)
            except Exception as e:  # stream reset by LB every ~5 min: reconnect
                log(f"events reconnect ({type(e).__name__}) rows={progress.get('rows')}")
                time.sleep(2)
        raise RuntimeError(f"export timed out after {timeout}s at rows={progress.get('rows')}")

    def page_all(self, path, params, limit=100, label=""):
        """Follow the table's cursor pagination. Returns (rows, tableTotalRows)."""
        rows, cursor, page, total = [], "", 1, None
        while True:
            q = {**params, "limit": limit, **({"cursor": cursor, "page": page} if cursor else {})}
            res = self.get(path, q)
            total = res.get("tableTotalRows", total)
            rows.extend(res.get("tableRows") or [])
            pg = res.get("tablePagination") or {}
            if not pg.get("hasMore") or not pg.get("nextCursor") or not res.get("tableRows"):
                return rows, total
            cursor, page = pg["nextCursor"], page + 1
            if page % 50 == 0:
                log(f"paging {label} {len(rows)}/{total}")


def download_gz(url, dest_gz):
    """Stream a GCS signed URL (direct, not proxied) into dest_gz. Returns data row count."""
    s = creq.Session(impersonate="chrome", timeout=1800)
    tmp = dest_gz.with_suffix(dest_gz.suffix + ".part")
    for attempt in range(5):
        try:
            r = s.get(url, stream=True)
            if r.status_code != 200:
                raise RuntimeError(f"download HTTP {r.status_code}")
            with gzip.open(tmp, "wb", compresslevel=6) as f:
                for chunk in r.iter_content():
                    f.write(chunk)
            break
        except Exception as e:
            log(f"download retry {attempt + 1}: {e}")
            time.sleep(15 * (attempt + 1))
    else:
        raise RuntimeError("download failed")
    with gzip.open(tmp, "rt", encoding="utf-8", newline="") as f:
        n = sum(1 for _ in csv.reader(f)) - 1
    tmp.rename(dest_gz)
    return max(n, 0)


if __name__ == "__main__":  # smoke test: one signed API call
    c = Client(Pacer(1.0))
    print(json.dumps(c.get("/realisasi/summary", {"tahun": 2027})["summary"]))
