"""Cross-check the loaded Iceberg tables against the local crawl parquet: row counts per tahun, a 2025
value sum per table, the Jev packages set, and the detail tables.

Config (env; defaults are relative to the repo root):
  INAPROC_DATA     the crawl data dir (default <repo>/data)
  INAPROC_JEV      the Jev work dir holding packages_scored.parquet (default $INAPROC_DATA/jev)
  MCP_URL          MCP endpoint (default https://inaproc-mcp.pwguler.workers.dev/mcp)
  MCP_TOKEN_FILE   file holding the client bearer token (default <repo>/token)
"""
import json, os, urllib.request, duckdb
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
D = os.path.expanduser(os.environ.get("INAPROC_DATA", str(ROOT / "data")))
J = os.path.expanduser(os.environ.get("INAPROC_JEV", f"{D}/jev"))
URL = os.environ.get("MCP_URL", "https://inaproc-mcp.pwguler.workers.dev/mcp")
T = open(os.path.expanduser(os.environ.get("MCP_TOKEN_FILE", str(ROOT / "token")))).read().strip()


def q(sql):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "query_sql", "arguments": {"sql": sql}}}).encode()
    r = urllib.request.Request(URL, body, {"Authorization": "Bearer " + T,
                                           "Content-Type": "application/json",
                                           "User-Agent": "inaproc-recon/1.0"})
    return json.load(urllib.request.urlopen(r, timeout=120))["result"]["structuredContent"]["rows"]


c = duckdb.connect()
bad = 0


def cmp(name, local, remote):
    global bad
    ok = local == remote
    bad += not ok
    print(f"{'OK ' if ok else 'BAD'} {name}: local {local} sql {remote}")


for view, tbl in [("rup", "rup"), ("rup_kegiatan", "rup_kegiatan"), ("realisasi", "realisasi"), ("realisasi_rup", "realisasi_rup")]:
    rem = {r["tahun"]: r["n"] for r in q(f"SELECT tahun, count(*) n FROM inaproc.{tbl} GROUP BY tahun")}
    for y in range(2022, 2028):
        f = {"rup": f"{D}/rup/rup_anggaran_{y}.parquet",
             "rup_kegiatan": f"{D}/rup/rup_kegiatan_{y}.parquet"}.get(view, f"{D}/{view}_{y}.parquet")
        loc = c.execute(f"select count(*) from read_parquet('{f}')").fetchone()[0] if os.path.exists(f) else None
        cmp(f"{tbl} {y}", loc, rem.get(y))
    col = 'total_nilai' if tbl != 'realisasi_rup' else 'nilai_realisasi'
    s = q(f"SELECT sum({col}) v FROM inaproc.{tbl} WHERE tahun = 2025")[0]["v"]
    f = {"rup": f"{D}/rup/rup_anggaran_2025.parquet",
         "rup_kegiatan": f"{D}/rup/rup_kegiatan_2025.parquet"}.get(view, f"{D}/{view}_2025.parquet")
    l = c.execute(f"select sum({col}) from read_parquet('{f}')").fetchone()[0]
    cmp(f"{tbl} 2025 sum({col})", round(float(l)), round(float(s)))

SCORED = f"{J}/packages_scored.parquet"
rem = {(r["source"], r["tahun"]): r["n"] for r in q("SELECT source, tahun, count(*) n FROM inaproc.packages GROUP BY source, tahun")}
for s_, y, n in c.execute(f"select source, tahun, count(*) from read_parquet('{SCORED}') group by 1,2 order by 1,2").fetchall():
    cmp(f"packages {s_} {y}", n, rem.get((s_, y)))
cmp("packages relevance>=75",
    c.execute(f"select count(*) from read_parquet('{SCORED}') where relevance>=75").fetchone()[0],
    q("SELECT count(*) n FROM inaproc.packages WHERE relevance >= 75")[0]["n"])

for kind, name in [("rup_detail", "rup"), ("rup_sumber_dana", "rup_sumber_dana"), ("tender_detail", "tender"),
                   ("tender_jadwal", "tender_jadwal"), ("ekatalog_barang", "ekatalog_barang"),
                   ("ekatalog_pesanan", "ekatalog_pesanan"), ("ekatalog_rup", "ekatalog_rup")]:
    cmp(f"packagedetails_{name}",
        c.execute(f"select count(*) from read_parquet('{D}/details/{kind}_*.parquet', union_by_name=true)").fetchone()[0],
        q(f"SELECT count(*) n FROM inaproc.packagedetails_{name}")[0]["n"])
print("MISMATCHES:", bad)
