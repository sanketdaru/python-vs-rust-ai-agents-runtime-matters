use crate::config::AppConfig;
use anyhow::Result;
use sha2::{Digest, Sha256};

fn stub(repo: &str, query: &str) -> String {
    let mut h = Sha256::new();
    h.update(format!("{repo}|{query}").as_bytes());
    let hex = hex::encode(h.finalize());
    format!("STUB_RESEARCH::{}", &hex[..16])
}

pub async fn research(cfg: &AppConfig, repo: &str, query: &str) -> Result<String> {
    if cfg.mode == "isolated" {
        return Ok(stub(repo, query));
    }
    use rmcp::{
        ServiceExt,
        model::{CallToolRequestParams, ClientCapabilities, ClientInfo, Implementation},
        transport::StreamableHttpClientTransport,
    };
    let transport = StreamableHttpClientTransport::from_uri(cfg.deepwiki.endpoint.clone());
    let client_info = ClientInfo::new(
        ClientCapabilities::default(),
        Implementation::new("supervisor", "0.1.0"),
    );
    let client = client_info.serve(transport).await?;
    let out = client
        .call_tool(
            CallToolRequestParams::new("ask_question").with_arguments(
                serde_json::json!({"repoName": repo, "question": query})
                    .as_object()
                    .cloned()
                    .unwrap(),
            ),
        )
        .await?;
    let text = serde_json::to_string(&out)?;
    client.cancel().await.ok();
    Ok(text)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stub_matches_python() {
        // python: hashlib.sha256(b"owner/repo|q").hexdigest()[:16]
        assert_eq!(stub("owner/repo", "q"), "STUB_RESEARCH::604488135ac5043e");
    }
}
