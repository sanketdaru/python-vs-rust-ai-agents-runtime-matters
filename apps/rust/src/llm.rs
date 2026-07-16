use crate::config::AppConfig;
use anyhow::Result;
use rig::client::CompletionClient;
use rig::completion::Prompt;
use rig::providers::{anthropic, openai};

/// LLM client built ONCE at startup and reused for every request. Building the rig client per call
/// (as before) spun up a fresh reqwest connection pool each time; under load that churned
/// connections to the LLM endpoint. Holding the client keeps its keep-alive pool warm.
pub enum LlmClient {
    Anthropic(anthropic::Client),
    OpenAi(openai::Client),
}

fn api_key(cfg: &AppConfig) -> String {
    if cfg.mode == "isolated" {
        "mock".to_string()
    } else {
        std::env::var("ANTHROPIC_API_KEY")
            .or_else(|_| std::env::var("AZURE_OPENAI_API_KEY"))
            .unwrap_or_else(|_| "mock".to_string())
    }
}

pub fn build_client(cfg: &AppConfig) -> Result<LlmClient> {
    let key = api_key(cfg);
    if cfg.provider == "anthropic" {
        Ok(LlmClient::Anthropic(
            anthropic::Client::builder()
                .api_key(&key)
                .base_url(&cfg.llm_base_url)
                .build()?,
        ))
    } else {
        // mock + azure_openai speak the OpenAI chat-completions API; ensure the base ends in /v1.
        let base = if cfg.llm_base_url.trim_end_matches('/').ends_with("/v1") {
            cfg.llm_base_url.clone()
        } else {
            format!("{}/v1", cfg.llm_base_url.trim_end_matches('/'))
        };
        Ok(LlmClient::OpenAi(
            openai::Client::builder().api_key(&key).base_url(&base).build()?,
        ))
    }
}

pub async fn call_text(client: &LlmClient, model: &str, system: &str, user: &str) -> Result<String> {
    match client {
        LlmClient::Anthropic(c) => {
            let agent = c.agent(model).preamble(system).build();
            Ok(agent.prompt(user).await?)
        }
        LlmClient::OpenAi(c) => {
            // rig's default openai client targets the Responses API (/v1/responses); the mock (and
            // the Python runtime) speak chat completions, so switch to the completions API.
            // `completions_api()` consumes self; clone is cheap (reqwest client is Arc-backed, so the
            // keep-alive connection pool is shared across clones).
            let agent = c.clone().completions_api().agent(model).preamble(system).build();
            Ok(agent.prompt(user).await?)
        }
    }
}
