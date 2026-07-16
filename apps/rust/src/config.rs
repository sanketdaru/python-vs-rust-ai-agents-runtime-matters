use anyhow::Result;
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Debug, Deserialize)]
struct AgentYaml {
    model: String,
    prompts: BTreeMap<String, String>,
    tools: Tools,
    thresholds: Thresholds,
    workload: Workload,
}
#[derive(Debug, Deserialize)]
struct Tools {
    deepwiki: Deepwiki,
}
#[derive(Debug, Clone, Deserialize)]
pub struct Deepwiki {
    pub endpoint: String,
    pub repo: String,
}
#[derive(Debug, Clone, Deserialize)]
pub struct Thresholds {
    pub dedup_similarity: f64,
    pub top_k: usize,
}
#[derive(Debug, Clone, Deserialize)]
pub struct Workload {
    pub num_docs: usize,
    pub chunk_chars: usize,
    pub vector_dim: usize,
}

#[derive(Debug, Deserialize)]
struct RuntimeYaml {
    mode: String,
    provider: String,
    providers: BTreeMap<String, Provider>,
    float_tolerance: f64,
    server: Server,
}
#[derive(Debug, Deserialize)]
struct Provider {
    base_url: String,
}
#[derive(Debug, Deserialize)]
struct Server {
    rust_port: u16,
}

#[derive(Debug, Clone)]
pub struct Pg {
    pub host: String,
    pub port: u16,
    pub user: String,
    pub password: String,
    pub dbname: String,
}
#[derive(Debug, Clone)]
pub struct S3 {
    pub endpoint: String,
    pub access_key: String,
    pub secret_key: String,
    pub bucket: String,
}

#[derive(Debug, Clone)]
pub struct AppConfig {
    pub mode: String,
    pub provider: String,
    pub llm_base_url: String,
    pub llm_model: String,
    pub prompts: BTreeMap<String, String>,
    pub deepwiki: Deepwiki,
    pub thresholds: Thresholds,
    pub workload: Workload,
    pub float_tolerance: f64,
    pub app_port: u16,
    pub pg: Pg,
    pub s3: S3,
}

fn env(k: &str, default: &str) -> String {
    std::env::var(k).unwrap_or_else(|_| default.to_string())
}

pub fn load_config() -> Result<AppConfig> {
    let agent: AgentYaml = serde_norway::from_str(&std::fs::read_to_string(env(
        "AGENT_CONFIG",
        "config/agent.yaml",
    ))?)?;
    let runtime: RuntimeYaml = serde_norway::from_str(&std::fs::read_to_string(env(
        "RUNTIME_CONFIG",
        "config/runtime.yaml",
    ))?)?;

    let base_url = std::env::var("LLM_BASE_URL")
        .unwrap_or_else(|_| runtime.providers[&runtime.provider].base_url.clone());
    let llm_model = std::env::var("LLM_MODEL").unwrap_or_else(|_| agent.model.clone());

    Ok(AppConfig {
        mode: runtime.mode,
        provider: runtime.provider,
        llm_base_url: base_url,
        llm_model,
        prompts: agent.prompts,
        deepwiki: agent.tools.deepwiki,
        thresholds: agent.thresholds,
        workload: agent.workload,
        float_tolerance: runtime.float_tolerance,
        app_port: env("APP_PORT", &runtime.server.rust_port.to_string()).parse()?,
        pg: Pg {
            host: env("POSTGRES_HOST", "localhost"),
            port: env("POSTGRES_PORT", "5432").parse()?,
            user: env("POSTGRES_USER", "agent"),
            password: env("POSTGRES_PASSWORD", "agent"),
            dbname: env("POSTGRES_DB", "agentbench"),
        },
        s3: S3 {
            endpoint: env("MINIO_ENDPOINT", "http://localhost:9010"),
            access_key: env("MINIO_ROOT_USER", "minioadmin"),
            secret_key: env("MINIO_ROOT_PASSWORD", "minioadmin"),
            bucket: env("MINIO_BUCKET", "corpus"),
        },
    })
}
