"""DeepWiki MCP research tool. Deterministic stub in isolated mode."""
from __future__ import annotations

import hashlib

from langchain_mcp_adapters.client import MultiServerMCPClient


def _stub(repo, query):
    h = hashlib.sha256(f"{repo}|{query}".encode()).hexdigest()[:16]
    return f"STUB_RESEARCH::{h}"


async def research(cfg, repo, query):
    if cfg.mode == "isolated":
        return _stub(repo, query)
    client = MultiServerMCPClient(
        {"deepwiki": {"transport": "streamable_http", "url": cfg.deepwiki["endpoint"]}}
    )
    tools = await client.get_tools()
    ask = next(t for t in tools if "ask" in t.name.lower())
    result = await ask.ainvoke({"repoName": repo, "question": query})
    return result if isinstance(result, str) else str(result)
