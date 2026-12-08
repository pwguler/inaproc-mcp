#!/usr/bin/env bash
# Finish setup once the Cloudflare tokens exist (see docs/setup.md):
#   catalog_token : Account API token, R2 Storage Write + R2 Data Catalog Write + R2 SQL Read, bucket inaproc
#   basin_token   : Account API token, R2 Storage Read + R2 Data Catalog Read + R2 SQL Read, bucket inaproc
#                   (falls back to catalog_token when absent)
# Steps: enable Basin Catalog on inaproc, load the 4 Iceberg tables, set the Worker secret, run the done check.
#
# Env: CF_ACCOUNT_ID (required), CF_API_TOKEN_FILE (token used to deploy and set secrets),
#      R2_BUCKET (default inaproc)
set -euo pipefail
cd "$(dirname "$0")/.."
: "${CF_ACCOUNT_ID:?set CF_ACCOUNT_ID to your Cloudflare account id}"
CF_API_TOKEN_FILE=${CF_API_TOKEN_FILE:-$HOME/handoffs/belajar-web/context/cf_api_token}
export CF_ACCOUNT_ID
export R2_BUCKET=${R2_BUCKET:-inaproc}
export CLOUDFLARE_ACCOUNT_ID=$CF_ACCOUNT_ID
W="npx -y wrangler@4.165.0"

chmod 600 catalog_token basin_token 2>/dev/null || true
CLOUDFLARE_API_TOKEN=$(cat catalog_token) $W basin catalog enable "$R2_BUCKET" 2>&1 | grep -v -i token || true
uv run -q --with 'pyiceberg[pyarrow]' --with duckdb python loader/load.py
BT=$( [ -f basin_token ] && echo basin_token || echo catalog_token )
(cd worker && tr -d '\n' < "../$BT" | CLOUDFLARE_API_TOKEN=$(cat "$CF_API_TOKEN_FILE") $W secret put BASIN_TOKEN)
./scripts/done_check.sh
