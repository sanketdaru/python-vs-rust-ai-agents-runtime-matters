use crate::Resources;
use crate::store::StepMetrics;
use crate::{llm, mcp_client, metrics, processing, store};
use anyhow::Result;
use async_trait::async_trait;
use graph_flow::{
    Context, ExecutionStatus, FlowRunner, GraphBuilder, InMemorySessionStorage, NextAction,
    Session, SessionStorage, Task, TaskResult,
};
use std::sync::Arc;
use std::time::Instant;
use uuid::Uuid;

// helper: record ms into context + prometheus
fn stamp(ctx: &Context, step: &'static str, t0: Instant) {
    let ms = t0.elapsed().as_secs_f64() * 1000.0;
    metrics::record_step(step, ms / 1000.0);
    ctx.set_sync(format!("{step}_ms"), ms);
}

fn to_gf(e: anyhow::Error) -> graph_flow::GraphError {
    graph_flow::GraphError::TaskExecutionFailed(e.to_string())
}

struct Pre {
    res: Arc<Resources>,
}
#[async_trait]
impl Task for Pre {
    fn id(&self) -> &str {
        "pre"
    }
    async fn run(&self, ctx: Context) -> graph_flow::Result<TaskResult> {
        let t0 = Instant::now();
        let cfg = &self.res.config;
        let docs = store::load_corpus(&self.res).await.map_err(to_gf)?;
        let chunks = processing::chunk_docs(&docs, cfg.workload.chunk_chars);
        let vectors: Vec<Vec<f64>> = chunks
            .iter()
            .map(|c| processing::embed(&c.text, cfg.workload.vector_dim))
            .collect();
        let _matrix = processing::similarity_matrix(&vectors); // CPU workload (rayon), unused
        // store chunk texts + ids for later stages
        let texts: Vec<(usize, String)> =
            chunks.iter().map(|c| (c.chunk_id, c.text.clone())).collect();
        ctx.set_sync("chunks", texts);
        stamp(&ctx, "pre", t0);
        Ok(TaskResult::new(None, NextAction::Continue))
    }
}

struct Supervisor {
    res: Arc<Resources>,
}
#[async_trait]
impl Task for Supervisor {
    fn id(&self) -> &str {
        "supervisor"
    }
    async fn run(&self, ctx: Context) -> graph_flow::Result<TaskResult> {
        let t0 = Instant::now();
        let cfg = &self.res.config;
        let query: String = ctx.get_sync("query").unwrap_or_default();
        metrics::inc_llm("supervisor");
        let _ = llm::call_text(
            &self.res.llm,
            &cfg.llm_model,
            &cfg.prompts["supervisor"],
            &query,
        )
        .await
        .map_err(to_gf)?;
        stamp(&ctx, "supervisor", t0);
        Ok(TaskResult::new(None, NextAction::Continue))
    }
}

struct WorkerA {
    res: Arc<Resources>,
}
#[async_trait]
impl Task for WorkerA {
    fn id(&self) -> &str {
        "worker_a"
    }
    async fn run(&self, ctx: Context) -> graph_flow::Result<TaskResult> {
        let t0 = Instant::now();
        let repo: String = ctx.get_sync("repo").unwrap_or_default();
        let query: String = ctx.get_sync("query").unwrap_or_default();
        metrics::inc_tool();
        let summary = mcp_client::research(&self.res.config, &repo, &query)
            .await
            .map_err(to_gf)?;
        ctx.set_sync("research_summary", summary);
        stamp(&ctx, "worker_a", t0);
        Ok(TaskResult::new(None, NextAction::Continue))
    }
}

struct WorkerB {
    res: Arc<Resources>,
}
#[async_trait]
impl Task for WorkerB {
    fn id(&self) -> &str {
        "worker_b"
    }
    async fn run(&self, ctx: Context) -> graph_flow::Result<TaskResult> {
        let t0 = Instant::now();
        let cfg = &self.res.config;
        let query: String = ctx.get_sync("query").unwrap_or_default();
        let chunks: Vec<(usize, String)> = ctx.get_sync("chunks").unwrap_or_default();
        // IDENTICAL to Plan 2: query + "\n\n" + first 3 chunk texts joined by " "
        let ctx_str = chunks
            .iter()
            .take(3)
            .map(|(_, t)| t.clone())
            .collect::<Vec<_>>()
            .join(" ");
        let user = format!("{query}\n\n{ctx_str}");
        metrics::inc_llm("worker_b");
        let summary = llm::call_text(&self.res.llm, &cfg.llm_model, &cfg.prompts["worker_b"], &user)
            .await
            .map_err(to_gf)?;
        ctx.set_sync("analysis_summary", summary);
        stamp(&ctx, "worker_b", t0);
        Ok(TaskResult::new(None, NextAction::Continue))
    }
}

struct Aggregate {
    res: Arc<Resources>,
}
#[async_trait]
impl Task for Aggregate {
    fn id(&self) -> &str {
        "aggregate"
    }
    async fn run(&self, ctx: Context) -> graph_flow::Result<TaskResult> {
        let t0 = Instant::now();
        let cfg = &self.res.config;
        let r: String = ctx.get_sync("research_summary").unwrap_or_default();
        let a: String = ctx.get_sync("analysis_summary").unwrap_or_default();
        metrics::inc_llm("aggregate");
        let _ = llm::call_text(
            &self.res.llm,
            &cfg.llm_model,
            &cfg.prompts["aggregate"],
            &format!("{r}\n{a}"),
        )
        .await
        .map_err(to_gf)?;
        stamp(&ctx, "aggregate", t0);
        Ok(TaskResult::new(None, NextAction::Continue))
    }
}

struct Post {
    res: Arc<Resources>,
}
#[async_trait]
impl Task for Post {
    fn id(&self) -> &str {
        "post"
    }
    async fn run(&self, ctx: Context) -> graph_flow::Result<TaskResult> {
        let t0 = Instant::now();
        let cfg = &self.res.config;
        let chunks_raw: Vec<(usize, String)> = ctx.get_sync("chunks").unwrap_or_default();
        let research: String = ctx.get_sync("research_summary").unwrap_or_default();
        let analysis: String = ctx.get_sync("analysis_summary").unwrap_or_default();
        let dim = cfg.workload.vector_dim;
        let chunks: Vec<processing::Chunk> = chunks_raw
            .iter()
            .map(|(id, t)| processing::Chunk {
                chunk_id: *id,
                text: t.clone(),
            })
            .collect();
        let vectors: Vec<Vec<f64>> = chunks.iter().map(|c| processing::embed(&c.text, dim)).collect();
        let findings = processing::rank_findings(
            &chunks,
            &vectors,
            &research,
            &analysis,
            dim,
            cfg.thresholds.dedup_similarity,
            cfg.thresholds.top_k,
        );
        ctx.set_sync("findings", serde_json::to_value(&findings).unwrap());
        stamp(&ctx, "post", t0);
        Ok(TaskResult::new(None, NextAction::End))
    }
}

pub async fn run_dag(
    res: Arc<Resources>,
    request_id: &str,
    repo: &str,
    query: &str,
) -> Result<serde_json::Value> {
    let (pre, sup, wa, wb, agg, post) = (
        Arc::new(Pre { res: res.clone() }),
        Arc::new(Supervisor { res: res.clone() }),
        Arc::new(WorkerA { res: res.clone() }),
        Arc::new(WorkerB { res: res.clone() }),
        Arc::new(Aggregate { res: res.clone() }),
        Arc::new(Post { res: res.clone() }),
    );
    let graph = Arc::new(
        GraphBuilder::new("agent")
            .add_task(pre.clone())
            .add_task(sup.clone())
            .add_task(wa.clone())
            .add_task(wb.clone())
            .add_task(agg.clone())
            .add_task(post.clone())
            .add_edge(pre.id(), sup.id())
            .add_edge(sup.id(), wa.id())
            .add_edge(wa.id(), wb.id())
            .add_edge(wb.id(), agg.id())
            .add_edge(agg.id(), post.id())
            .build(),
    );

    let storage = Arc::new(InMemorySessionStorage::new());
    let session_id = Uuid::new_v4().to_string();
    let session = Session::new_from_task(session_id.clone(), pre.id());
    session.context.set_sync("repo", repo.to_string());
    session.context.set_sync("query", query.to_string());
    storage
        .save(session)
        .await
        .map_err(|e| anyhow::anyhow!("{e}"))?;

    let runner = FlowRunner::new(graph, storage.clone());
    loop {
        let r = runner
            .run(&session_id)
            .await
            .map_err(|e| anyhow::anyhow!("{e}"))?;
        match r.status {
            ExecutionStatus::Completed => break,
            ExecutionStatus::Error(e) => return Err(anyhow::anyhow!("{e}")),
            _ => continue,
        }
    }

    let sess = storage
        .get(&session_id)
        .await
        .map_err(|e| anyhow::anyhow!("{e}"))?
        .ok_or_else(|| anyhow::anyhow!("session gone"))?;
    let c = &sess.context;
    let g = |k: &str| -> f64 { c.get_sync::<f64>(k).unwrap_or(0.0) };
    let sm = StepMetrics {
        pre_ms: round4(g("pre_ms")),
        supervisor_ms: round4(g("supervisor_ms")),
        worker_a_ms: round4(g("worker_a_ms")),
        worker_b_ms: round4(g("worker_b_ms")),
        aggregate_ms: round4(g("aggregate_ms")),
        post_ms: round4(g("post_ms")),
        total_ms: round4(
            g("pre_ms")
                + g("supervisor_ms")
                + g("worker_a_ms")
                + g("worker_b_ms")
                + g("aggregate_ms")
                + g("post_ms"),
        ),
    };
    let run_id = Uuid::new_v4();
    let payload = serde_json::json!({
        "run_id": run_id.to_string(), "request_id": request_id, "runtime": "rust", "mode": res.config.mode,
        "ranked_findings": c.get_sync::<serde_json::Value>("findings").unwrap_or(serde_json::json!([])),
        "research_summary": c.get_sync::<String>("research_summary").unwrap_or_default(),
        "analysis_summary": c.get_sync::<String>("analysis_summary").unwrap_or_default(),
        "step_metrics": serde_json::to_value(&sm)?,
    });
    store::persist_run(&res, run_id, request_id, &res.config.mode, &sm, &payload).await?;
    Ok(payload)
}

fn round4(x: f64) -> f64 {
    (x * 10000.0).round() / 10000.0
}
