// node worker/test.mjs : self-check of SQL guard, auth, and MCP flow with a mocked Basin SQL API.
import assert from "node:assert/strict";
import worker, { checkSql } from "./src/index.js";

assert.equal(checkSql("select 1"), "select 1 LIMIT 5001");
assert.equal(checkSql("SELECT * FROM t LIMIT 10;"), "SELECT * FROM t LIMIT 10");
assert.equal(checkSql("show tables in inaproc"), "show tables in inaproc");
for (const bad of ["insert into t values (1)", "drop table x", "select 1; drop table x", "copy t to 'x'", "  "])
  assert.throws(() => checkSql(bad));

const env = { MCP_TOKEN: "t0k", BASIN_TOKEN: "b", ACCOUNT_ID: "acc", BUCKET: "inaproc" };
let sent;
globalThis.fetch = async (url, init) => {
  sent = { url, body: JSON.parse(init.body) };
  const rows = Array.from({ length: 6000 }, (_, i) => ({ n: i }));
  return new Response(JSON.stringify({ success: true, result: { schema: [{ name: "n" }], rows, metrics: { bytes_scanned: 1, files_scanned: 1 } } }));
};
const call = (body, token = "t0k") =>
  worker.fetch(new Request("https://x/mcp", { method: "POST", headers: token ? { Authorization: `Bearer ${token}` } : {}, body: JSON.stringify(body) }), env);

assert.equal((await call({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} }, null)).status, 401);
assert.equal((await call({ jsonrpc: "2.0", id: 1, method: "initialize", params: {} }, "wrong")).status, 401);
const init = await (await call({ jsonrpc: "2.0", id: 1, method: "initialize", params: { protocolVersion: "2025-03-26" } })).json();
assert.equal(init.result.serverInfo.name, "inaproc-mcp");
assert.equal((await call({ jsonrpc: "2.0", method: "notifications/initialized" })).status, 202);
const list = await (await call({ jsonrpc: "2.0", id: 2, method: "tools/list" })).json();
assert.deepEqual(list.result.tools.map((t) => t.name), ["query_sql", "list_tables", "describe_table"]);
const q = await (await call({ jsonrpc: "2.0", id: 3, method: "tools/call", params: { name: "query_sql", arguments: { sql: "select n from inaproc.rup" } } })).json();
assert.equal(sent.body.query, "select n from inaproc.rup LIMIT 5001");
assert.equal(sent.body.warehouse, "acc_inaproc");
assert.equal(q.result.structuredContent.rows.length, 5000);
assert.equal(q.result.structuredContent.truncated, true);
const bad = await (await call({ jsonrpc: "2.0", id: 4, method: "tools/call", params: { name: "query_sql", arguments: { sql: "delete from inaproc.rup" } } })).json();
assert.equal(bad.result.isError, true);
const d = await (await call({ jsonrpc: "2.0", id: 5, method: "tools/call", params: { name: "describe_table", arguments: { table: "rup; drop" } } })).json();
assert.equal(d.result.isError, true);
console.log("ok");
