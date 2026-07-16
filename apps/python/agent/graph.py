"""LangGraph supervisor DAG: pre -> supervisor -> worker_a/worker_b -> aggregate -> post."""
from __future__ import annotations

import asyncio
import time
import uuid
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph

from agent.llm import call_text
from agent.mcp_client import research
from agent.processing import chunk_docs, embed, rank_findings, similarity_matrix
from agent.store import load_corpus, persist_run


class State(TypedDict):
    request_id: str
    repo: str
    query: str
    chunks: list
    vectors: list
    research_summary: str
    analysis_summary: str
    ranked_findings: list
    timings: Annotated[dict, lambda a, b: {**a, **b}]


def _timed(name, fn):
    async def wrapper(state):
        from agent.metrics import STEP_LAT
        t0 = time.perf_counter()
        with STEP_LAT.labels(step=name).time():
            out = await fn(state)
        out = dict(out)
        out["timings"] = {f"{name}_ms": (time.perf_counter() - t0) * 1000.0}
        return out
    return wrapper


def build(cfg, res):
    llm = res.llm

    async def pre(state):
        def _work():
            docs = load_corpus(cfg, res.s3)
            chunks = chunk_docs(docs, cfg.workload["chunk_chars"])
            vectors = [embed(c["text"], cfg.workload["vector_dim"]) for c in chunks]
            similarity_matrix(vectors)  # CPU workload (priority D); result intentionally unused
            return chunks, vectors
        chunks, vectors = await asyncio.to_thread(_work)
        return {"chunks": chunks, "vectors": vectors}

    async def supervisor(state):
        # 1 LLM call — routing decision (fixed: both workers always run)
        from agent.metrics import LLM_CALLS
        LLM_CALLS.labels(step="supervisor").inc()
        await asyncio.to_thread(call_text, llm, cfg.prompts["supervisor"], state["query"])
        return {}

    async def worker_a(state):
        from agent.metrics import TOOL_CALLS
        TOOL_CALLS.inc()
        summary = await research(cfg, state["repo"], state["query"])  # 1 MCP tool call
        return {"research_summary": summary}

    async def worker_b(state):
        from agent.metrics import LLM_CALLS
        ctx = " ".join(c["text"] for c in state["chunks"][:3])
        LLM_CALLS.labels(step="worker_b").inc()
        summary = await asyncio.to_thread(
            call_text, llm, cfg.prompts["worker_b"], f"{state['query']}\n\n{ctx}")  # 1 LLM call
        return {"analysis_summary": summary}

    async def aggregate(state):
        from agent.metrics import LLM_CALLS
        LLM_CALLS.labels(step="aggregate").inc()
        await asyncio.to_thread(
            call_text, llm, cfg.prompts["aggregate"],
            f"{state['research_summary']}\n{state['analysis_summary']}")  # 1 LLM call
        return {}

    async def post(state):
        findings = rank_findings(
            state["chunks"], state["vectors"],
            state["research_summary"], state["analysis_summary"],
            cfg.workload["vector_dim"], cfg.thresholds["dedup_similarity"],
            cfg.thresholds["top_k"])
        return {"ranked_findings": findings}

    g = StateGraph(State)
    g.add_node("pre", _timed("pre", pre))
    g.add_node("supervisor", _timed("supervisor", supervisor))
    g.add_node("worker_a", _timed("worker_a", worker_a))
    g.add_node("worker_b", _timed("worker_b", worker_b))
    g.add_node("aggregate", _timed("aggregate", aggregate))
    g.add_node("post", _timed("post", post))
    g.add_edge(START, "pre")
    g.add_edge("pre", "supervisor")
    g.add_edge("supervisor", "worker_a")
    g.add_edge("worker_a", "worker_b")
    g.add_edge("worker_b", "aggregate")
    g.add_edge("aggregate", "post")
    g.add_edge("post", END)
    return g.compile()


async def run_dag(res, request_id, repo, query):
    cfg = res.cfg
    graph = res.graph
    run_id = str(uuid.uuid4())
    init = {"request_id": request_id, "repo": repo, "query": query,
            "chunks": [], "vectors": [], "research_summary": "", "analysis_summary": "",
            "ranked_findings": [], "timings": {}}
    final = await graph.ainvoke(init)
    t = final["timings"]
    step_metrics = {k: round(t.get(k, 0.0), 4) for k in
                    ("pre_ms", "supervisor_ms", "worker_a_ms", "worker_b_ms",
                     "aggregate_ms", "post_ms")}
    step_metrics["total_ms"] = round(sum(step_metrics.values()), 4)
    payload = {
        "run_id": run_id, "request_id": request_id, "runtime": "python", "mode": cfg.mode,
        "ranked_findings": final["ranked_findings"],
        "research_summary": final["research_summary"],
        "analysis_summary": final["analysis_summary"],
        "step_metrics": step_metrics,
    }
    await asyncio.to_thread(persist_run, cfg, res.pool, res.s3, run_id, request_id, cfg.mode,
                            step_metrics, payload)
    return payload
