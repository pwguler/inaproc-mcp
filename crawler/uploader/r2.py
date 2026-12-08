"""R2 (bucket `inaproc`) S3 client from a Cloudflare API token; never prints secrets.

R2 S3 credentials derive from an API token: access key id = token id, secret = sha256(token value).
INAPROC_CF_TOKEN_FILE points at the token file (default <repo>/cf_api_token).
"""
import hashlib
import json
import os
import urllib.request
from pathlib import Path

import boto3

TOKEN_FILE = os.path.expanduser(os.environ.get(
    "INAPROC_CF_TOKEN_FILE", str(Path(__file__).resolve().parents[2] / "cf_api_token")))
BUCKET = os.environ.get("R2_BUCKET", "inaproc")


def client():
    tok = open(TOKEN_FILE).read().strip()

    def cf(path):
        req = urllib.request.Request("https://api.cloudflare.com/client/v4" + path,
                                     headers={"Authorization": "Bearer " + tok})
        return json.load(urllib.request.urlopen(req, timeout=30))["result"]

    acc = cf("/accounts")[0]["id"]
    return boto3.client("s3", endpoint_url=f"https://{acc}.r2.cloudflarestorage.com",
                        aws_access_key_id=cf("/user/tokens/verify")["id"],
                        aws_secret_access_key=hashlib.sha256(tok.encode()).hexdigest(),
                        region_name="auto")


if __name__ == "__main__":
    r = client().list_objects_v2(Bucket=BUCKET, MaxKeys=50)
    print("S3 auth ok; objects in bucket:", r.get("KeyCount"))
