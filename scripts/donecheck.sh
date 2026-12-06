#!/usr/bin/env bash
# Remote done check: no token -> 401; with token -> initialize, list_tables, a real query.
# Env: MCP_URL (default the live deployment), MCP_TOKEN_FILE (default <repo>/token)
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
U=${MCP_URL:-https://inaproc-mcp.pwguler.workers.dev/mcp}
T=$(cat "${MCP_TOKEN_FILE:-$R/token}")
post() { curl -sS -X POST "$U" -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' "$@"; }

echo "no token  -> HTTP $(post -o /dev/null -w '%{http_code}' -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}')"
echo "bad token -> HTTP $(post -o /dev/null -w '%{http_code}' -H 'Authorization: Bearer nope' -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}')"
echo "initialize:"; post -H "Authorization: Bearer $T" -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"1"}}}'; echo
call() { post -H "Authorization: Bearer $T" -d "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"$1\",\"arguments\":$2}}" | python3 -c '
import json,sys; r=json.load(sys.stdin)["result"]
if r.get("isError"): print("ERROR:", r["content"][0]["text"]); sys.exit(1)
o=r["structuredContent"]; print("columns:", o["columns"], "| bytes_scanned:", o.get("bytes_scanned"), "files:", o.get("files_scanned"))
for row in o["rows"][:30]: print("  ", row)'; }
echo "list_tables:"; call list_tables '{}'
echo "query_sql rup count per tahun:"; time call query_sql '{"sql":"SELECT tahun, count(*) AS n FROM inaproc.rup GROUP BY tahun ORDER BY tahun"}'
