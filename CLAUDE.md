# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

A head-to-head runtime/NFR comparison of the *same* multi-agent supervisor DAG built twice:
Python (LangGraph + FastAPI, `apps/python`) and Rust (Axum + graph-flow + rig, `apps/rust`).
Everything else — the DAG shape, the shared config contract, Postgres, MinIO, the (mock or real)
LLM, and the DeepWiki MCP server — is identical, so measured deltas in latency/throughput/
memory/CPU/cold-start are attributable to the runtime alone.

## The central invariant: behavioral equivalence

Both agents MUST produce byte-for-byte equivalent output for the same input in `isolated` mode:
identical `ranked_findings` chunk-id/source sequence, scores within `float_tolerance` (1e-9), and
equal summaries. This is the publication contract — the whole comparison is meaningless if it breaks.

Any change to workload logic (`apps/*/…/processing`, `graph`, `store`, `config/agent.yaml`) MUST be
mirrored in **both** runtimes and validated with `make equiv` before it can be trusted. `check_equivalence.py`
names the first divergent field on failure. When editing one runtime's processing/ranking/chunking,
port the exact same change to the other — the code comments cross-reference each other for this reason.

## Config split (two files, different roles)

- `config/agent.yaml` — **workload/DAG behavior**, shared and identical for both runtimes. Editing
  `workload.*` (num_docs, chunk_chars, vector_dim), `thresholds.*`, prompts, or tools changes what
  both agents *compute* → re-run `make equiv`.
- `config/runtime.yaml` — **deployment knobs**: `mode` (isolated|realistic), `provider`, ports.
  `isolated` (mock LLM, deterministic research stub, no network) is where NFR deltas are measured;
  sweep/benchmark interpretation only holds in isolated mode. `realistic` uses a real provider + real
  DeepWiki MCP and is non-deterministic (equivalence rig is isolated-only).
- Both are validated against `config/schema/*.json` via `make validate-config`.

## DAG note

The README's mermaid diagram shows workers A/B in parallel, but both runtimes actually execute the
chain **sequentially**: `pre → supervisor → worker_a → worker_b → aggregate → post`
(`apps/python/agent/graph.py`, `apps/rust/src/graph.rs`). Per request: 3 LLM calls (supervisor,
worker_b, aggregate) + 1 MCP tool call (worker_a). `pre`/`post` are the CPU-bound stages (similarity
matrix). Stated bias: pre/post is pure-language (no numpy); Rust uses rayon/threads, Python stays
single-threaded (GIL).

## Everything runs in containers

No local Python/Rust/k6 toolchain needed — `make` targets shell out to `docker`/`docker compose`.
Target is **native docker-ce on the Linux host (Ubuntu)**; raw compose calls pass `--env-file .env`.
Start by copying `.env.example` → `.env`.

## Common commands

```bash
make benchmark            # full pipeline: up → seed → build both → coldstart → prime → bench → sweep → report
make up                   # start shared infra (postgres, minio, mock-llm, prometheus, cadvisor, grafana), waits for health
make seed                 # load deterministic corpus into MinIO + Postgres

make build-python / build-rust
make test-python          # pytest -m 'not integration', in a python:3.13-slim container, no infra
make test-rust            # host cargo test (no infra)
make lint-python          # byte-compile (compileall)
make lint-rust            # cargo clippy --all-targets -D warnings

make equiv                # equivalence gate — MUST pass before trusting any numbers
make invoke-python / invoke-rust   # fire one POST /invoke at a running agent
make dev-python / dev-rust         # run an agent on the host against localhost infra ports (interactive dev)
```

Run a single Python test: append a pytest node id to the container command, e.g.
`docker run --rm -v $PWD/apps/python:/w:Z -v $PWD/config:/config:Z,ro -w /w python:3.13-slim sh -c "pip install -q -r requirements.txt pytest==9.1.1 && AGENT_CONFIG=/config/agent.yaml RUNTIME_CONFIG=/config/runtime.yaml python -m pytest -q tests/test_processing.py::test_name"`.
Single Rust test: `cd apps/rust && cargo test <name>`.

The agents run as **compose services** (not `make dev-*`) during benchmarking so they're scraped and
measured identically. `make dev-*` is only for interactive local development.

## Metrics / measurement

CPU and RSS are **self-reported by each agent** from `/proc/self` via `/metrics`
(`process_cpu_seconds_total`, `process_resident_memory_bytes` — `prometheus_client` ProcessCollector
on Python, `metrics-process` crate on Rust). This is cgroup-independent, so it works on any engine
with no cAdvisor/cgroup setup. `RESULTS.md` reports the CPU-seconds counter delta over the run
(baseline from `make cpu-baseline`) and peak RSS. cAdvisor is optional (container-level infra view
only) and has native-docker-ce gotchas documented in README "Known environment notes".

k6 exit 99 (threshold breach) is recorded as data, not a pipeline failure — the equivalence rig is
the only gate. Env knobs (`RATE`, `DURATION`, `SWEEP_RATES`, `*_CPUSET`, etc.) are documented in the
README "Tunable parameters" table; cpusets assume an 8-core host.

## Ports

python-agent 8001 · rust-agent 8002 (`/invoke`, `/healthz`, `/metrics` each) · mock-llm 8090 ·
Prometheus 9090 · Grafana 3000 (admin/admin) · cAdvisor 8080 · MinIO 9010/9011 · Postgres 5432.
```
