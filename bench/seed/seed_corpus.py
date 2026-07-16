"""Deterministic corpus loader: fixed docs -> MinIO + corpus_manifest. Idempotent."""
import hashlib
import os
from pathlib import Path

import boto3
import psycopg
import yaml

ROOT = Path(__file__).resolve().parents[2]
CFG = yaml.safe_load((ROOT / "config/agent.yaml").read_text())
NUM_DOCS = CFG["workload"]["num_docs"]
CHUNK_CHARS = CFG["workload"]["chunk_chars"]

# host-side ports (loader runs in a container reaching the host).
# Docker exposes the host as host.docker.internal (podman used host.containers.internal).
HOST = os.environ.get("SEED_HOST", "host.docker.internal")
PG = dict(host=HOST, port=int(os.environ.get("POSTGRES_PORT", "5432")),
          user=os.environ.get("POSTGRES_USER", "agent"),
          password=os.environ.get("POSTGRES_PASSWORD", "agent"),
          dbname=os.environ.get("POSTGRES_DB", "agentbench"))
S3_ENDPOINT = f"http://{HOST}:{os.environ.get('MINIO_API_PORT', '9000')}"
BUCKET = os.environ.get("MINIO_BUCKET", "corpus")


def make_doc(i: int) -> bytes:
    # Deterministic body: repeat a per-doc seed sentence to ~4 chunks worth.
    base = f"Document {i} about repository analysis and agent runtimes. "
    target = CHUNK_CHARS * 4
    body = (base * ((target // len(base)) + 1))[:target]
    return body.encode()


def main() -> int:
    s3 = boto3.client("s3", endpoint_url=S3_ENDPOINT,
                      aws_access_key_id=os.environ.get("MINIO_ROOT_USER", "minioadmin"),
                      aws_secret_access_key=os.environ.get("MINIO_ROOT_PASSWORD", "minioadmin"))
    rows = []
    for i in range(NUM_DOCS):
        key = f"doc-{i:03d}.txt"
        body = make_doc(i)
        s3.put_object(Bucket=BUCKET, Key=key, Body=body)
        rows.append((key, hashlib.sha256(body).hexdigest(), len(body)))

    with psycopg.connect(**PG) as conn, conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO corpus_manifest (doc_key, sha256, n_bytes) VALUES (%s,%s,%s) "
            "ON CONFLICT (doc_key) DO UPDATE SET sha256=EXCLUDED.sha256, n_bytes=EXCLUDED.n_bytes",
            rows)
        conn.commit()
    print(f"SEED OK: {NUM_DOCS} docs -> minio bucket '{BUCKET}' + corpus_manifest")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
