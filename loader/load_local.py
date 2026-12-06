"""Load local derived tables into Basin Catalog namespace inaproc (one commit each, overwrite on rerun).
- packages: jev/full/packages_scored.parquet (value >= Rp 500 juta, score_batch 'full_500jt')
  UNION ALL derived/packages_extra.parquet (RUP Rp 100-500 juta, 'pemda_100jt' / 'kl_100jt')
- packagedetails_*: data/details/<kind>_<tahun>.parquet, tahun taken from the file name

Config (env, with defaults for the kognos layout):
  CF_ACCOUNT_ID      Cloudflare account id (required)
  CATALOG_TOKEN_FILE token with Basin Catalog write + R2 write (default ~/handoffs/inaproc-mcp/catalog_token)
  INAPROC_PROJECT    project root holding data/ and jev/ (default ~/handoffs/inaproc-realisasi)
  INAPROC_DATA       the crawl data dir (default $INAPROC_PROJECT/data)
  INAPROC_MCP        this checkout, for derived/packages_extra.parquet (default ~/handoffs/inaproc-mcp)

Run: uv run --with 'pyiceberg[pyarrow]' --with duckdb loader/load_local.py
Rebuild extras first if needed: uv run --with duckdb loader/build_packages_extra.py
"""
import os, sys, duckdb
from pyiceberg.catalog.rest import RestCatalog


def need(key, what):
    value = os.environ.get(key)
    if not value:
        sys.exit(f"{key} is not set ({what})")
    return value


ACC = need("CF_ACCOUNT_ID", "your Cloudflare account id")
P = os.path.expanduser(os.environ.get("INAPROC_PROJECT", "~/handoffs/inaproc-realisasi"))
D = os.path.expanduser(os.environ.get("INAPROC_DATA", f"{P}/data"))
M = os.path.expanduser(os.environ.get("INAPROC_MCP", "~/handoffs/inaproc-mcp"))
CATALOG_TOKEN = os.path.expanduser(os.environ.get("CATALOG_TOKEN_FILE", "~/handoffs/inaproc-mcp/catalog_token"))
COLS = ("source, tahun, kode, sumber, unit, kode_rup, nama_paket, instansi, satker, value, "
        "order_value, jenis_pengadaan, metode_pengadaan, rup_view, norm, category, relevance, cat_conf")
SRC = {"packages": (
    f"select {COLS}, 'full_500jt' as score_batch from read_parquet('{P}/jev/full/packages_scored.parquet') "
    f"union all "
    f"select {COLS}, score_batch from read_parquet('{M}/derived/packages_extra.parquet')"
)}
for kind, name in [("rup_detail", "rup"), ("rup_sumber_dana", "rup_sumber_dana"), ("tender_detail", "tender"),
                   ("tender_jadwal", "tender_jadwal"), ("ekatalog_barang", "ekatalog_barang"),
                   ("ekatalog_pesanan", "ekatalog_pesanan"), ("ekatalog_rup", "ekatalog_rup")]:
    SRC[f"packagedetails_{name}"] = (
        f"select * exclude (filename), cast(regexp_extract(filename, '_(\\d{{4}})\\.parquet$', 1) as integer) as tahun "
        f"from read_parquet('{D}/details/{kind}_*.parquet', union_by_name=true, filename=true)")
cat = RestCatalog(name="inaproc", warehouse=f"{ACC}_inaproc",
                  uri=f"https://catalog.cloudflarestorage.com/{ACC}/inaproc",
                  token=open(CATALOG_TOKEN).read().strip())
c = duckdb.connect()
for name, sql in SRC.items():
    t = c.sql(sql).to_arrow_table()
    t = t.cast(t.schema.remove_metadata())
    ident = ("inaproc", name)
    if cat.table_exists(ident):
        cat.drop_table(ident)  # derived table, rebuilt from local files each run
    tbl = cat.create_table(ident, schema=t.schema)
    if name == "packages":
        with tbl.update_spec() as u:
            u.add_identity("tahun")
        tbl = cat.load_table(ident)
    tbl.append(t)
    print(name, "committed", t.num_rows, flush=True)
