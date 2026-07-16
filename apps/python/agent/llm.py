"""LLM provider factory. Points at the mock server in isolated mode."""
from __future__ import annotations

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI


def make_llm(cfg):
    if cfg.provider == "anthropic":
        return ChatAnthropic(model=cfg.llm_model, base_url=cfg.llm_base_url,
                             api_key="mock" if cfg.mode == "isolated" else None,
                             max_tokens=512, timeout=30, max_retries=1)
    # mock + azure_openai both use the OpenAI-shaped endpoint (mock serves /v1/chat/completions)
    base = cfg.llm_base_url.rstrip("/")
    if not base.endswith("/v1"):
        base = base + "/v1"
    return ChatOpenAI(model=cfg.llm_model, base_url=base,
                      api_key="mock" if cfg.mode == "isolated" else None,
                      max_retries=1, timeout=30)


def call_text(llm, system, user):
    resp = llm.invoke([SystemMessage(content=system), HumanMessage(content=user)])
    return resp.content if isinstance(resp.content, str) else str(resp.content)
