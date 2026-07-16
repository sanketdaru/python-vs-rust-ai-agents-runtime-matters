"""FastAPI surface: /invoke, /healthz, /metrics."""
from __future__ import annotations

import uuid

from fastapi import FastAPI
from prometheus_client import make_asgi_app
from pydantic import BaseModel

from agent.config import load_config
from agent.graph import build, run_dag
from agent.llm import make_llm
from agent.store import make_pool, make_s3


class Resources:
    """Per-process shared resources built ONCE at startup and reused for every request: the S3
    client, the Postgres connection pool, the LLM, and the compiled LangGraph. Previously each
    /invoke rebuilt the graph and opened fresh S3/DB connections."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.s3 = make_s3(cfg)
        self.pool = make_pool(cfg)
        self.llm = make_llm(cfg)
        self.graph = build(cfg, self)


config = load_config()
resources = Resources(config)
app = FastAPI(title="agent-python")
app.mount("/metrics", make_asgi_app())


class InvokeReq(BaseModel):
    query: str
    repo: str | None = None
    request_id: str | None = None


@app.get("/healthz")
async def healthz():
    return {"status": "ok", "runtime": "python", "mode": config.mode}


@app.post("/invoke")
async def invoke(req: InvokeReq):
    from agent.metrics import INFLIGHT, REQUESTS
    REQUESTS.inc()
    INFLIGHT.inc()
    try:
        repo = req.repo or config.deepwiki["repo"]
        request_id = req.request_id or str(uuid.uuid4())
        return await run_dag(resources, request_id, repo, req.query)
    finally:
        INFLIGHT.dec()
