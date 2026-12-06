// Remote MCP server (stateless streamable HTTP, JSON responses) over Basin SQL for bucket `inaproc`.
// Secrets: MCP_TOKEN (client bearer), BASIN_TOKEN (Cloudflare API token: Basin SQL read, Basin Catalog read, R2 read).

const NS = "inaproc";
const MAX_ROWS = 5000;
const TABLES = ["rup", "rup_kegiatan", "realisasi", "realisasi_rup", "packages", "packagedetails_rup", "packagedetails_rup_sumber_dana", "packagedetails_tender", "packagedetails_tender_jadwal", "packagedetails_ekatalog_barang", "packagedetails_ekatalog_pesanan", "packagedetails_ekatalog_rup"];
const PROTOCOL = "2025-06-18";

const QUERY_DESC = `Run one read-only SQL query (Basin SQL, DataFusion dialect) on INAPROC procurement data.
Tables (namespace ${NS}, partitioned by tahun 2022-2027): ${NS}.rup, ${NS}.rup_kegiatan (RUP plans, value total_nilai),
${NS}.realisasi (realized packages, values nilai_pagu/total_nilai), ${NS}.realisasi_rup (RUP vs realisasi, nilai_pagu_perencanaan/nilai_realisasi).
${NS}.packages (filtered packages: RUP and realisasi at value >= Rp 500 juta as score_batch full_500jt, plus RUP at Rp 100-500 juta as pemda_100jt or kl_100jt; source rup/realisasi, kode (kode_rup for RUP, kode_paket for realisasi), kode_rup, tahun, instansi, satker, value, category, relevance 0-100 to Intiva/Intek/eBdesk, score_batch).
Package details (fetched for relevance >= 75 plus a random sample): ${NS}.packagedetails_rup and packagedetails_rup_sumber_dana (by kode_rup: jadwal kontrak, pagu, sumber dana),
packagedetails_tender and packagedetails_tender_jadwal (by kode_paket: HPS, metode evaluasi, schedule), packagedetails_ekatalog_barang/_pesanan/_rup (by kode_paket: items, prices, orders).
Common columns: nama_instansi, satker (unified satuan kerja), kode_rup, nama_paket, metode_pengadaan, jenis_pengadaan, sumber_dana, tahun.
Rules: only SELECT/WITH/EXPLAIN/SHOW/DESCRIBE; max ${MAX_ROWS} rows returned (LIMIT <= 10000); always filter on tahun when you can;
never add realisasi values to RUP values (different measures). Joins, CTEs, window functions and approx_* aggregates work.
Examples:
  SELECT tahun, count(*) AS n FROM ${NS}.rup GROUP BY tahun ORDER BY tahun
  SELECT satker, sum(total_nilai) AS pagu FROM ${NS}.rup WHERE tahun = 2026 AND nama_instansi = 'Kota Bandung' GROUP BY satker ORDER BY pagu DESC LIMIT 20
  SELECT r.kode_rup, r.nama_paket, r.total_nilai, x.total_nilai AS realisasi FROM ${NS}.rup r JOIN ${NS}.realisasi x ON x.kode_rup = r.kode_rup AND x.tahun = r.tahun WHERE r.tahun = 2025 AND r.nama_instansi = 'Kota Bandung' LIMIT 50`;

const TOOLS = [
  {
    name: "query_sql",
    description: QUERY_DESC,
    inputSchema: { type: "object", properties: { sql: { type: "string", description: "One read-only SQL statement" } }, required: ["sql"] },
    annotations: { readOnlyHint: true, openWorldHint: false },
  },
  {
    name: "list_tables",
    description: `List the tables in namespace ${NS}.`,
    inputSchema: { type: "object", properties: {} },
    annotations: { readOnlyHint: true, openWorldHint: false },
  },
  {
    name: "describe_table",
    description: `Show columns and types of a table: one of ${TABLES.join(", ")}.`,
    inputSchema: { type: "object", properties: { table: { type: "string", enum: TABLES } }, required: ["table"] },
    annotations: { readOnlyHint: true, openWorldHint: false },
  },
];

// Basin SQL rejects writes itself; this is defense in depth and keeps errors readable.
export function checkSql(sql) {
  const s = sql.trim().replace(/;\s*$/, "");
  if (!s) throw new Error("empty query");
  if (s.includes(";")) throw new Error("only one statement per call");
  if (!/^(select|with|explain|show|describe)\b/i.test(s)) throw new Error("only SELECT/WITH/EXPLAIN/SHOW/DESCRIBE queries are allowed");
  // add a cap when the query has no LIMIT anywhere; results are also truncated below
  if (/^(select|with)\b/i.test(s) && !/\blimit\s+\d+/i.test(s)) return `${s} LIMIT ${MAX_ROWS + 1}`;
  return s;
}

async function basin(env, sql) {
  const warehouse = `${env.ACCOUNT_ID}_${env.BUCKET}`;
  const res = await fetch(`https://api.sql.cloudflarestorage.com/api/v1/accounts/${env.ACCOUNT_ID}/basin-sql/query/${env.BUCKET}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${env.BASIN_TOKEN}`, "Content-Type": "application/json" },
    body: JSON.stringify({ warehouse, query: sql }),
  });
  const text = await res.text();
  let body;
  try { body = JSON.parse(text); } catch { throw new Error(`Basin SQL HTTP ${res.status}: ${text.slice(0, 300)}`); }
  if (!body.success) throw new Error(`Basin SQL error: ${(body.errors || []).map((e) => `${e.code}: ${e.message}`).join("; ") || res.status}`);
  const r = body.result || {};
  const rows = r.rows || [];
  return {
    columns: (r.schema || []).map((f) => f.name),
    rows: rows.slice(0, MAX_ROWS),
    truncated: rows.length > MAX_ROWS,
    bytes_scanned: r.metrics?.bytes_scanned,
    files_scanned: r.metrics?.files_scanned,
  };
}

async function callTool(env, name, args = {}) {
  if (name === "query_sql") return basin(env, checkSql(String(args.sql ?? "")));
  if (name === "list_tables") return basin(env, `SHOW TABLES IN ${NS}`);
  if (name === "describe_table") {
    if (!TABLES.includes(args.table)) throw new Error(`table must be one of ${TABLES.join(", ")}`);
    return basin(env, `DESCRIBE ${NS}.${args.table}`);
  }
  throw new Error(`unknown tool ${name}`);
}

async function rpc(env, msg) {
  const { id, method, params } = msg;
  const ok = (result) => ({ jsonrpc: "2.0", id, result });
  switch (method) {
    case "initialize":
      return ok({
        protocolVersion: params?.protocolVersion || PROTOCOL,
        capabilities: { tools: {} },
        serverInfo: { name: "inaproc-mcp", version: "1.0.0" },
        instructions: "SQL over INAPROC procurement data (RUP and realisasi, 2022-2027). Start with list_tables/describe_table, then query_sql.",
      });
    case "ping":
      return ok({});
    case "tools/list":
      return ok({ tools: TOOLS });
    case "tools/call":
      try {
        const out = await callTool(env, params?.name, params?.arguments);
        return ok({ content: [{ type: "text", text: JSON.stringify(out) }], structuredContent: out });
      } catch (e) {
        return ok({ content: [{ type: "text", text: String(e.message || e) }], isError: true });
      }
    default:
      return { jsonrpc: "2.0", id, error: { code: -32601, message: `method not found: ${method}` } };
  }
}

function safeEqual(a, b) {
  const x = new TextEncoder().encode(a), y = new TextEncoder().encode(b);
  if (x.length !== y.length) return false;
  let d = 0;
  for (let i = 0; i < x.length; i++) d |= x[i] ^ y[i];
  return d === 0;
}

const json = (body, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", ...headers } });

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname !== "/mcp") return json({ error: "not found; MCP endpoint is /mcp" }, 404);
    const auth = request.headers.get("Authorization") || "";
    if (!env.MCP_TOKEN || !auth.startsWith("Bearer ") || !safeEqual(auth.slice(7), env.MCP_TOKEN))
      return json({ error: "unauthorized" }, 401, { "WWW-Authenticate": 'Bearer realm="inaproc-mcp"' });
    if (request.method === "GET") return new Response("SSE stream not offered; POST JSON-RPC to /mcp", { status: 405, headers: { Allow: "POST, DELETE" } });
    if (request.method === "DELETE") return new Response(null, { status: 204 });
    if (request.method !== "POST") return new Response(null, { status: 405, headers: { Allow: "POST" } });

    let msg;
    try { msg = await request.json(); } catch { return json({ jsonrpc: "2.0", id: null, error: { code: -32700, message: "parse error" } }, 400); }
    const batch = Array.isArray(msg);
    const replies = (await Promise.all((batch ? msg : [msg]).map((m) => (m.id === undefined ? null : rpc(env, m))))).filter(Boolean);
    if (!replies.length) return new Response(null, { status: 202 });
    return json(batch ? replies : replies[0]);
  },
};
