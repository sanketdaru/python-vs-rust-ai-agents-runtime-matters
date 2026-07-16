mod config;
mod graph;
mod llm;
mod mcp_client;
mod metrics;
mod processing;
mod store;

use axum::{Json, Router, routing::get, routing::post};
use serde::Deserialize;
use serde_json::json;
use std::sync::Arc;

/// Per-process shared resources, built ONCE at startup and reused for every request: the DB pool,
/// the S3 client, and the LLM client. Previously each /invoke created its own PgPool + S3 + LLM
/// clients, which under load exhausted Postgres connections (30s sqlx acquire timeout) and churned
/// connections to MinIO and the mock LLM.
pub struct Resources {
    pub config: config::AppConfig,
    pub pg: sqlx::PgPool,
    pub s3: aws_sdk_s3::Client,
    pub llm: llm::LlmClient,
}

pub struct AppState {
    pub res: Arc<Resources>,
    pub prom: metrics_exporter_prometheus::PrometheusHandle,
    pub proc_collector: metrics_process::Collector,
}

async fn healthz(state: axum::extract::State<Arc<AppState>>) -> Json<serde_json::Value> {
    Json(json!({"status":"ok","runtime":"rust","mode": state.res.config.mode}))
}

#[derive(Deserialize)]
struct InvokeReq {
    query: String,
    repo: Option<String>,
    request_id: Option<String>,
}

async fn invoke(
    state: axum::extract::State<Arc<AppState>>,
    Json(req): Json<InvokeReq>,
) -> Result<Json<serde_json::Value>, (axum::http::StatusCode, String)> {
    metrics::inc_request();
    metrics::inflight(1.0);
    let repo = req
        .repo
        .unwrap_or_else(|| state.res.config.deepwiki.repo.clone());
    let request_id = req
        .request_id
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
    let out = graph::run_dag(state.res.clone(), &request_id, &repo, &req.query).await;
    metrics::inflight(-1.0);
    out.map(Json)
        .map_err(|e| (axum::http::StatusCode::INTERNAL_SERVER_ERROR, e.to_string()))
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let prom = metrics::init();
    let proc_collector = metrics::process_collector();
    let config = config::load_config()?;
    let port = config.app_port;
    // Build shared clients once at startup.
    let pg = store::pg_pool(&config).await?;
    let s3 = store::s3_client(&config);
    let llm = llm::build_client(&config)?;
    let res = Arc::new(Resources {
        config,
        pg,
        s3,
        llm,
    });
    let state = Arc::new(AppState {
        res,
        prom,
        proc_collector,
    });

    let metrics_state = state.clone();
    let app = Router::new()
        .route("/healthz", get(healthz))
        .route("/invoke", post(invoke))
        .route(
            "/metrics",
            get(move || {
                let s = metrics_state.clone();
                async move {
                    s.proc_collector.collect(); // refresh process_* gauges/counters from /proc/self
                    s.prom.render()
                }
            }),
        )
        .with_state(state);

    let listener = tokio::net::TcpListener::bind(("0.0.0.0", port)).await?;
    println!("agent-rust listening on :{port}");
    axum::serve(listener, app).await?;
    Ok(())
}
