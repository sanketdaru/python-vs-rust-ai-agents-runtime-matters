"""Prometheus metrics — identical metric names/shapes to the Rust runtime."""
from prometheus_client import Counter, Gauge, Histogram

STEP_LAT = Histogram("agent_step_seconds", "per-step latency (seconds)", ["step"],
                     # top buckets extend past 10s so saturated step latencies still land in a finite
                     # bucket (else histogram_quantile over an all-+Inf population returns NaN).
                     buckets=(.001, .005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 20, 30, 60))
REQUESTS = Counter("agent_requests_total", "total /invoke requests")
LLM_CALLS = Counter("agent_llm_calls_total", "LLM calls", ["step"])
TOOL_CALLS = Counter("agent_tool_calls_total", "MCP tool calls")
INFLIGHT = Gauge("agent_inflight", "in-flight requests")
