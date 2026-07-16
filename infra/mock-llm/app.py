"""Deterministic stub LLM. Non-blocking latency; response keyed ONLY on user-message text
so different clients (LangChain, rig) that send the same user content get the same reply."""
import asyncio
import hashlib
import os

from fastapi import FastAPI, Request

LATENCY_MS = int(os.environ.get("MOCK_LLM_LATENCY_MS", "200"))
app = FastAPI()


def _user_text_openai(body) -> str:
    parts = []
    for m in body.get("messages", []):
        if m.get("role") == "user":
            c = m.get("content", "")
            parts.append(c if isinstance(c, str) else str(c))
    return "\n".join(parts)


def _user_text_anthropic(body) -> str:
    parts = []
    for m in body.get("messages", []):
        if m.get("role") == "user":
            c = m.get("content", "")
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, list):
                parts.extend(blk.get("text", "") for blk in c if isinstance(blk, dict))
    return "\n".join(parts)


def _text(seed: str) -> str:
    return f"MOCK_RESPONSE::{hashlib.sha256(seed.encode()).hexdigest()[:16]}"


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


@app.post("/v1/messages")
async def anthropic_messages(req: Request):
    body = await req.json()
    await asyncio.sleep(LATENCY_MS / 1000.0)
    text = _text(_user_text_anthropic(body))
    return {
        "id": "msg_mock", "type": "message", "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "model": body.get("model", "mock-model-v1"), "stop_reason": "end_turn",
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


@app.post("/v1/chat/completions")
async def openai_chat(req: Request):
    body = await req.json()
    await asyncio.sleep(LATENCY_MS / 1000.0)
    text = _text(_user_text_openai(body))
    return {
        "id": "chatcmpl-mock", "object": "chat.completion",
        "created": 0,  # deterministic; required by strict clients (e.g. rig CompletionResponse)
        "model": body.get("model", "mock-model-v1"),
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
