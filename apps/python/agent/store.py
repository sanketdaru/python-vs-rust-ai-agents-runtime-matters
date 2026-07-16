"""MinIO corpus loader + Postgres/artifact persistence.

The S3 client and Postgres connection pool are built ONCE at startup (see Resources in server.py) and
passed in here. Previously every /invoke created a fresh boto3 client and a fresh psycopg connection,
which under load exhausted Postgres connections and churned connections to MinIO.
"""
from __future__ import annotations

import json

import boto3
from psycopg_pool import ConnectionPool


def make_s3(cfg):
    return boto3.client(
        "s3",
        endpoint_url=cfg.s3["endpoint"],
        aws_access_key_id=cfg.s3["access_key"],
        aws_secret_access_key=cfg.s3["secret_key"],
        region_name="us-east-1",
    )


def _dsn(cfg):
    p = cfg.pg
    return f"postgresql://{p['user']}:{p['password']}@{p['host']}:{p['port']}/{p['dbname']}"


def make_pool(cfg) -> ConnectionPool:
    # Shared, bounded pool reused for every request (open eagerly at startup).
    return ConnectionPool(_dsn(cfg), min_size=2, max_size=16, open=True)


def load_corpus(cfg, s3):
    bucket = cfg.s3["bucket"]
    n = cfg.workload["num_docs"]
    out = []
    for i in range(n):
        key = f"doc-{i:03d}.txt"
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        out.append((key, body))
    return sorted(out, key=lambda kv: kv[0])


def persist_run(cfg, pool, s3, run_id, request_id, mode, step_metrics, payload):
    artifact_key = f"results/{run_id}.json"
    s3.put_object(
        Bucket=cfg.s3["bucket"], Key=artifact_key,
        Body=json.dumps(payload).encode(),
    )
    order = ["pre", "supervisor", "worker_a", "worker_b", "aggregate", "post"]
    with pool.connection() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO runs (run_id, runtime, mode, finished_at, total_ms, status) "
            "VALUES (%s, 'python', %s, now(), %s, 'ok')",
            (run_id, mode, step_metrics["total_ms"]),
        )
        for seq, step in enumerate(order):
            cur.execute(
                "INSERT INTO steps (run_id, seq, step, duration_ms) VALUES (%s,%s,%s,%s)",
                (run_id, seq, step, step_metrics[f"{step}_ms"]),
            )
        cur.execute(
            "INSERT INTO results (run_id, payload, artifact_key) VALUES (%s,%s,%s)",
            (run_id, json.dumps(payload), artifact_key),
        )
        conn.commit()
    return artifact_key
