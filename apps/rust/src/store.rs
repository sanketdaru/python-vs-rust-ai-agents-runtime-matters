use crate::Resources;
use crate::config::AppConfig;
use anyhow::Result;
use aws_sdk_s3::Client as S3Client;
use aws_sdk_s3::config::{Credentials, Region};
use serde::Serialize;
use sqlx::PgPool;
use sqlx::postgres::PgPoolOptions;
use uuid::Uuid;

#[derive(Debug, Clone, Serialize)]
pub struct StepMetrics {
    pub pre_ms: f64,
    pub supervisor_ms: f64,
    pub worker_a_ms: f64,
    pub worker_b_ms: f64,
    pub aggregate_ms: f64,
    pub post_ms: f64,
    pub total_ms: f64,
}

fn aws_error<E: std::error::Error + 'static>(e: &E) -> String {
    let mut msg = e.to_string();
    let mut src = e.source();
    while let Some(s) = src {
        msg.push_str(" -> ");
        msg.push_str(&s.to_string());
        src = s.source();
    }
    msg
}

/// Build the shared S3 client ONCE at startup (see `Resources`). Reused for every request instead of
/// re-created per call, which previously opened fresh connections to MinIO on every /invoke.
pub fn s3_client(cfg: &AppConfig) -> S3Client {
    let creds = Credentials::new(
        cfg.s3.access_key.clone(),
        cfg.s3.secret_key.clone(),
        None,
        None,
        "static",
    );
    let conf = aws_sdk_s3::config::Builder::new()
        .behavior_version(aws_sdk_s3::config::BehaviorVersion::latest())
        .region(Region::new("us-east-1"))
        .endpoint_url(&cfg.s3.endpoint)
        .force_path_style(true)
        .credentials_provider(creds)
        .build();
    S3Client::from_conf(conf)
}

/// Build the shared Postgres pool ONCE at startup. Previously `persist_run` created a brand-new
/// `PgPool` on every request; under load that exhausted Postgres connections and requests stalled on
/// sqlx's 30s acquire timeout. A single shared pool bounds total connections and reuses them.
pub async fn pg_pool(cfg: &AppConfig) -> Result<PgPool> {
    let pool = PgPoolOptions::new()
        .max_connections(16)
        .connect(&dsn(cfg))
        .await?;
    Ok(pool)
}

pub async fn load_corpus(res: &Resources) -> Result<Vec<(String, Vec<u8>)>> {
    let cfg = &res.config;
    let s3 = &res.s3;
    let mut out = Vec::new();
    for i in 0..cfg.workload.num_docs {
        let key = format!("doc-{i:03}.txt");
        let obj = s3
            .get_object()
            .bucket(&cfg.s3.bucket)
            .key(&key)
            .send()
            .await
            .map_err(|e| anyhow::anyhow!("get_object {key}: {}", aws_error(&e)))?;
        let bytes = obj.body.collect().await?.into_bytes().to_vec();
        out.push((key, bytes));
    }
    out.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(out)
}

fn dsn(cfg: &AppConfig) -> String {
    let p = &cfg.pg;
    format!(
        "postgres://{}:{}@{}:{}/{}",
        p.user, p.password, p.host, p.port, p.dbname
    )
}

pub async fn persist_run(
    res: &Resources,
    run_id: Uuid,
    request_id: &str,
    mode: &str,
    sm: &StepMetrics,
    payload: &serde_json::Value,
) -> Result<String> {
    let cfg = &res.config;
    let pool = &res.pg;
    let artifact_key = format!("results/{run_id}.json");
    res.s3
        .put_object()
        .bucket(&cfg.s3.bucket)
        .key(&artifact_key)
        .body(serde_json::to_vec(payload)?.into())
        .send()
        .await?;

    sqlx::query(
        "INSERT INTO runs (run_id, runtime, mode, finished_at, total_ms, status) \
                 VALUES ($1,'rust',$2, now(), $3,'ok')",
    )
    .bind(run_id)
    .bind(mode)
    .bind(sm.total_ms)
    .execute(pool)
    .await?;
    let steps = [
        ("pre", sm.pre_ms),
        ("supervisor", sm.supervisor_ms),
        ("worker_a", sm.worker_a_ms),
        ("worker_b", sm.worker_b_ms),
        ("aggregate", sm.aggregate_ms),
        ("post", sm.post_ms),
    ];
    for (seq, (step, dur)) in steps.iter().enumerate() {
        sqlx::query("INSERT INTO steps (run_id, seq, step, duration_ms) VALUES ($1,$2,$3,$4)")
            .bind(run_id)
            .bind(seq as i32)
            .bind(*step)
            .bind(*dur)
            .execute(pool)
            .await?;
    }
    sqlx::query("INSERT INTO results (run_id, payload, artifact_key) VALUES ($1,$2,$3)")
        .bind(run_id)
        .bind(sqlx::types::Json(payload))
        .bind(&artifact_key)
        .execute(pool)
        .await?;
    let _ = request_id; // request_id lives in payload, not a runs column (parity with Plan 2)
    Ok(artifact_key)
}
