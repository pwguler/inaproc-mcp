# inaproc-mcp

Remote MCP server for read-only SQL over Indonesian public-procurement data from
[data.inaproc.id](https://data.inaproc.id): RUP plans and realisasi spend for 2022-2027, plus
Jev-scored packages and package details. It runs on Cloudflare Workers and queries Iceberg tables in
R2 through Basin SQL, so there is no server to keep.

**Endpoint:** `https://inaproc-mcp.pwguler.workers.dev/mcp` (streamable HTTP, JSON responses,
stateless). Every request needs `Authorization: Bearer <TOKEN>`; without it the answer is HTTP 401.
Tools: `query_sql`, `list_tables`, `describe_table`.

## Connect

```bash
claude mcp add --transport http --scope user inaproc https://inaproc-mcp.pwguler.workers.dev/mcp \
  --header "Authorization: Bearer <TOKEN>"
```

Any MCP client takes the same URL and header:

```json
{
  "mcpServers": {
    "inaproc": {
      "url": "https://inaproc-mcp.pwguler.workers.dev/mcp",
      "headers": { "Authorization": "Bearer <TOKEN>" }
    }
  }
}
```

Cursor, Codex CLI, pi and plain curl: [docs/guide.md](docs/guide.md#add-it-to-a-client).

## Setup

Deploying or refreshing the data:

```bash
install -m 600 /dev/null catalog_token basin_token token   # Cloudflare tokens + client token
export CF_ACCOUNT_ID=<your-cloudflare-account-id>
./scripts/finish.sh    # enable the catalog, load the tables, set the secret, run the done check
node worker/test.mjs   # self-check: SQL guard, auth, MCP flow
```

Python tools (crawler, Jev, loader): `uv venv && uv pip install -r requirements.txt`, then run them from
the repo root with `.env` loaded (`set -a; . ./.env; set +a`; see [.env.example](.env.example)).

Token permissions, Worker config, the crawl and the refresh steps: [docs/setup.md](docs/setup.md).

## Layout

| path | what |
|---|---|
| `worker/` | the MCP server: `src/index.js`, `test.mjs`, `wrangler.toml` |
| `crawler/` | the crawl of data.inaproc.id (`python -m crawler.crawl`) and its uploader to R2 |
| `jev/` | the category and relevance scoring that fills `packages` |
| `loader/` | crawl Parquet and local scores into Iceberg tables |
| `scripts/` | setup, done check, progress and recon scripts |
| `docs/` | guide, setup, architecture, component notes and decisions |

## Docs

[docs/README.md](docs/README.md) indexes everything. Start with [docs/guide.md](docs/guide.md) to use it,
[docs/setup.md](docs/setup.md) to run it, [docs/architecture.md](docs/architecture.md) to see the stages,
and [docs/decisions/](docs/decisions) for why each part is built the way it is.

Values are rupiah. RUP is planned, realisasi is spent: never add them together. Crawl data, parquet,
logs and tokens are git-ignored.
