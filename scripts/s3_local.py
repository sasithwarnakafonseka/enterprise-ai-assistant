"""Local S3 (MinIO) helper for development.

    python scripts/s3_local.py seed      # create the bucket and upload the sample documents (idempotent)
    python scripts/s3_local.py list      # list what is in the bucket

Objects follow the same folder convention as the NAS, which decides access:
    <access_level>/<department>/<document_type>/<file>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core.config import get_settings  # noqa: E402
from app.retrieval.documents import load_documents  # noqa: E402


def client():
    import boto3

    s = get_settings()
    if not s.s3_bucket:
        raise SystemExit("S3_BUCKET is not set")
    return boto3.client("s3", endpoint_url=s.s3_endpoint_url or None, region_name=s.s3_region,
                        aws_access_key_id=s.s3_access_key_id or None,
                        aws_secret_access_key=s.s3_secret_access_key or None), s


def seed() -> dict:
    s3, s = client()
    existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
    if s.s3_bucket not in existing:
        kw = {} if s.s3_region == "us-east-1" else {"CreateBucketConfiguration": {"LocationConstraint": s.s3_region}}
        s3.create_bucket(Bucket=s.s3_bucket, **kw)
    s3.put_bucket_versioning(Bucket=s.s3_bucket, VersioningConfiguration={"Status": "Enabled"})
    # MinIO and S3 buckets are private by default; nothing here grants public access
    have = {o["Key"] for page in s3.get_paginator("list_objects_v2").paginate(Bucket=s.s3_bucket)
            for o in page.get("Contents", [])}
    prefix = s.s3_prefix.strip("/") + "/" if s.s3_prefix.strip("/") else ""
    uploaded = 0
    for doc in load_documents(s.documents_dir):
        m = doc["metadata"]
        key = f"{prefix}{m['access_level']}/{m['department']}/{m['document_type']}/{m['source_file']}"
        if key not in have:
            s3.put_object(Bucket=s.s3_bucket, Key=key, Body=(s.documents_dir / m["source_file"]).read_bytes(),
                          ContentType="text/markdown")
            uploaded += 1
    return {"bucket": s.s3_bucket, "uploaded": uploaded, "already_there": len(have)}


def list_objects() -> list[str]:
    s3, s = client()
    return sorted(o["Key"] for page in s3.get_paginator("list_objects_v2").paginate(Bucket=s.s3_bucket)
                  for o in page.get("Contents", []))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "seed":
        print(json.dumps(seed()))
    elif cmd == "list":
        print("\n".join(list_objects()))
    else:
        print(__doc__)
        sys.exit(1)
