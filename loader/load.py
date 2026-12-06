"""Load the R2 `view=*/tahun=*/part-0.parquet` files into Basin Catalog Iceberg tables.

The original objects are only read. One Iceberg table per view in namespace `inaproc`, partitioned by
identity(tahun). Adds `satker = coalesce(nama_satuan_kerja, nama_satker)` and drops the constant
`view` column. Columns missing in some years (e.g. cara_pengadaan_label) are NULL there.

Config (env, with defaults for the kognos layout):
  CF_ACCOUNT_ID     Cloudflare account id (required)
  R2_BUCKET         bucket name (default `inaproc`)
  R2_API_TOKEN_FILE file holding a Cloudflare API token with R2 Storage read (default
                    ~/handoffs/belajar-web/context/cf_api_token)
  CATALOG_TOKEN_FILE file holding a token with Basin Catalog write + R2 write
                    (default ~/handoffs/inaproc-mcp/catalog_token)
Run: uv run --with 'pyiceberg[pyarrow]' --with duckdb loader/load.py [view ...]
Reruns skip a tahun whose row count already matches; a partial tahun stops the run.
"""
import hashlib, json, os, sys, urllib.request

import duckdb
import pyarrow as pa
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.expressions import EqualTo


def need(key, what):
    value = os.environ.get(key)
    if not value:
        sys.exit(f"{key} is not set ({what})")
    return value


ACC = need("CF_ACCOUNT_ID", "your Cloudflare account id")
BUCKET = os.environ.get("R2_BUCKET", "inaproc")
NS = "inaproc"
VIEWS = {"rup": "rup", "rup-kegiatan": "rup_kegiatan", "realisasi": "realisasi", "realisasi-rup": "realisasi_rup"}
YEARS = range(2022, 2028)
UPLOAD_TOKEN = os.path.expanduser(os.environ.get("R2_API_TOKEN_FILE", "~/handoffs/belajar-web/context/cf_api_token"))
CATALOG_TOKEN = os.path.expanduser(os.environ.get("CATALOG_TOKEN_FILE", "~/handoffs/inaproc-mcp/catalog_token"))
BATCH = 1_000_000


def duck():
    tok = open(UPLOAD_TOKEN).read().strip()
    req = urllib.request.Request("https://api.cloudflare.com/client/v4/user/tokens/verify",
                                 headers={"Authorization": "Bearer " + tok})
    kid = json.load(urllib.request.urlopen(req, timeout=30))["result"]["id"]
    c = duckdb.connect()
    c.execute(f"CREATE SECRET r2 (TYPE r2, KEY_ID '{kid}', "
              f"SECRET '{hashlib.sha256(tok.encode()).hexdigest()}', ACCOUNT_ID '{ACC}')")
    return c


def year_sql(c, view, y):
    """SELECT for one year file, projected onto the union of columns of all years of the view."""
    allcols = c.execute(f"DESCRIBE SELECT * FROM read_parquet('r2://{BUCKET}/view={view}/*/*.parquet', "
                        f"union_by_name=true)").fetchall()
    have = {r[0] for r in c.execute(f"DESCRIBE SELECT * FROM read_parquet("
                                     f"'r2://{BUCKET}/view={view}/tahun={y}/*.parquet')").fetchall()}
    sel = [f'"{n}"' if n in have else f'NULL::{t} AS "{n}"' for n, t, *_ in allcols if n not in ("view", "tahun")]
    sat = [n for n in ("nama_satuan_kerja", "nama_satker") if n in have]
    sel.append(f"coalesce({', '.join(sat)}) AS satker" if sat else "NULL::VARCHAR AS satker")
    sel.append(f"CAST({y} AS INTEGER) AS tahun")
    return f"SELECT {', '.join(sel)} FROM read_parquet('r2://{BUCKET}/view={view}/tahun={y}/*.parquet')"


def main(views):
    c = duck()
    catalog = RestCatalog(name="inaproc", warehouse=f"{ACC}_{BUCKET}",
                          uri=f"https://catalog.cloudflarestorage.com/{ACC}/{BUCKET}",
                          token=open(CATALOG_TOKEN).read().strip())
    catalog.create_namespace_if_not_exists(NS)
    for view in views:
        name = (NS, VIEWS[view])
        schema = c.sql(year_sql(c, view, 2026) + " LIMIT 0").to_arrow_table().schema
        if not catalog.table_exists(name):
            t = catalog.create_table(name, schema=schema)
            with t.update_spec() as u:
                u.add_identity("tahun")
        table = catalog.load_table(name)
        for y in YEARS:
            sql = year_sql(c, view, y)
            want = c.execute(f"SELECT count(*) FROM ({sql})").fetchall()[0][0]
            have = (table.scan(row_filter=EqualTo("tahun", y), selected_fields=("tahun",)).to_arrow().num_rows
                    if table.current_snapshot() else 0)
            if have == want:
                print(f"{view} {y}: {have} rows already loaded", flush=True)
                continue
            n = 0
            # One commit per tahun (Basin Catalog rate-limits commits); a partial tahun is replaced atomically.
            with table.transaction() as tx:
                if have:
                    print(f"{view} {y}: replacing partial load {have}/{want}", flush=True)
                    tx.delete(EqualTo("tahun", y))
                buf, rows = [], 0
                for batch in c.sql(sql).to_arrow_reader(BATCH):
                    buf.append(batch); rows += batch.num_rows
                    if rows >= BATCH:
                        part = pa.Table.from_batches(buf).cast(schema)
                        tx.append(part); n += part.num_rows; buf, rows = [], 0
                        print(f"{view} {y}: {n}/{want}", flush=True)
                if buf:
                    part = pa.Table.from_batches(buf).cast(schema)
                    tx.append(part); n += part.num_rows
                assert n == want, (view, y, n, want)
            print(f"{view} {y}: committed {n}", flush=True)
            table = catalog.load_table(name)


if __name__ == "__main__":
    main(sys.argv[1:] or list(VIEWS))
