.DEFAULT_GOAL := help
COMPOSE := docker compose --env-file .env -f infra/compose.yml
PYIMG := python:3.13-slim
RUNPY := docker run --rm -v $(PWD):/w:Z -w /w $(PYIMG) sh -c

.PHONY: help validate-config up down ps logs seed

help: ## List targets
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

validate-config: ## Validate config/*.yaml against config/schema/*.json
	$(RUNPY) "pip install -q pyyaml jsonschema && python bench/tools/validate_config.py"

up: ## Start shared infra (build mock-llm, wait for health)
	cp -n .env.example .env || true
	$(COMPOSE) up -d --build
	@echo "waiting for postgres + minio + mock-llm health..."
	@for svc in agentbench-postgres-1 agentbench-minio-1 agentbench-mock-llm-1; do \
	  for i in $$(seq 1 30); do \
	    status=$$(docker inspect -f '{{.State.Health.Status}}' $$svc 2>/dev/null || echo missing); \
	    [ "$$status" = "healthy" ] && { echo "  $$svc healthy"; break; }; \
	    [ "$$i" = "30" ] && { echo "  TIMEOUT $$svc (status=$$status)"; exit 1; }; \
	    sleep 2; \
	  done; \
	done
	@$(COMPOSE) ps

down: ## Stop shared infra
	$(COMPOSE) down

ps: ## Show services
	$(COMPOSE) ps

logs: ## Tail logs
	$(COMPOSE) logs -f

seed: ## Load deterministic corpus into MinIO + Postgres
	docker run --rm --add-host=host.docker.internal:host-gateway --env-file .env -v $(PWD):/w:Z -w /w $(PYIMG) sh -c "pip install -q boto3 psycopg[binary] pyyaml && python bench/seed/seed_corpus.py"

.PHONY: build-python test-python dev-python lint-python invoke-python

build-python: ## Build the Python agent image
	$(COMPOSE) build python-agent

test-python: ## Run Python unit tests (no infra needed)
	docker run --rm -v $(PWD)/apps/python:/w:Z -v $(PWD)/config:/config:Z,ro -w /w $(PYIMG) \
	  sh -c "pip install -q -r requirements.txt pytest==9.1.1 && AGENT_CONFIG=/config/agent.yaml RUNTIME_CONFIG=/config/runtime.yaml python -m pytest -q -m 'not integration'"

dev-python: ## Run the Python agent on the host (localhost infra ports)
	cd apps/python && AGENT_CONFIG=../../config/agent.yaml RUNTIME_CONFIG=../../config/runtime.yaml \
	  LLM_BASE_URL=http://localhost:8090 POSTGRES_HOST=localhost MINIO_ENDPOINT=http://localhost:9010 \
	  POSTGRES_USER=agent POSTGRES_PASSWORD=agent POSTGRES_DB=agentbench \
	  MINIO_ROOT_USER=minioadmin MINIO_ROOT_PASSWORD=minioadmin MINIO_BUCKET=corpus \
	  uvicorn agent.server:app --host 0.0.0.0 --port 8001

lint-python: ## Byte-compile check (no extra tooling)
	docker run --rm -v $(PWD)/apps/python:/w:Z -w /w $(PYIMG) python -m compileall -q agent

invoke-python: ## Fire one request at the running python-agent
	@curl -s -X POST localhost:8001/invoke -H 'content-type: application/json' -d '{"query":"what is this repo about?"}'

.PHONY: build-rust test-rust dev-rust lint-rust invoke-rust

build-rust: ## Build the Rust agent image
	$(COMPOSE) build rust-agent

test-rust: ## Run Rust unit tests (host cargo; no infra needed)
	cd apps/rust && cargo test 2>&1 | tail -20

dev-rust: ## Run the Rust agent on the host (localhost infra ports)
	cd apps/rust && AGENT_CONFIG=../../config/agent.yaml RUNTIME_CONFIG=../../config/runtime.yaml \
	  APP_PORT=8002 LLM_BASE_URL=http://localhost:8090 POSTGRES_HOST=localhost \
	  MINIO_ENDPOINT=http://localhost:9010 POSTGRES_USER=agent POSTGRES_PASSWORD=agent \
	  POSTGRES_DB=agentbench MINIO_ROOT_USER=minioadmin MINIO_ROOT_PASSWORD=minioadmin \
	  MINIO_BUCKET=corpus cargo run

lint-rust: ## Clippy
	cd apps/rust && cargo clippy --all-targets -- -D warnings

invoke-rust: ## Fire one request at the running rust-agent
	@curl -s -X POST localhost:8002/invoke -H 'content-type: application/json' -d '{"query":"what is this repo about?"}'

.PHONY: equiv
equiv: ## Run behavioral-equivalence check (both agents, isolated mode)
	docker run --rm --network agentbench_default \
	  -e PY_URL=http://python-agent:8001/invoke -e RS_URL=http://rust-agent:8002/invoke \
	  -e FLOAT_TOLERANCE=1e-9 \
	  -v $(PWD)/bench:/bench:Z -w /bench $(PYIMG) python equivalence/check_equivalence.py

.PHONY: bench-latency bench-throughput bench
# k6 pinned to its own cores (4-5) so the load generator doesn't steal the agent-under-test's cores
# (agents 0-3, deps 6-7 via compose cpuset). Keeps the CPU-vs-load numbers about the agent, not k6.
K6 := docker run --rm --user 0 --cpuset-cpus=4-5 --network agentbench_default -v $(PWD)/bench:/bench:Z

# k6 exit 99 = threshold breach (recorded as data, not a pipeline failure — equiv rig is the gate).
# Any other non-zero (connection/script error) is a real failure and aborts.
# Default RATE=10: below Python's observed saturation cliff (~20-25rps, see sweep table), so the
# headline latency numbers describe steady-state behavior, not a saturation collapse. Pass RATE=
# explicitly to probe higher load — the sweep chart is where the collapse story belongs.
bench-latency: ## RUNTIME=python|rust : constant-rate latency run
	mkdir -p bench/report/out
	$(K6) -e TARGET_URL=http://$(RUNTIME)-agent:$(if $(filter python,$(RUNTIME)),8001,8002)/invoke \
	  -e RATE=$(if $(RATE),$(RATE),10) -e DURATION=$(if $(DURATION),$(DURATION),30s) \
	  docker.io/grafana/k6:latest run --summary-export=/bench/report/out/latency-$(RUNTIME).json /bench/k6/latency.js; \
	  ec=$$?; [ $$ec -eq 0 ] || [ $$ec -eq 99 ] || exit $$ec

bench-throughput: ## RUNTIME=python|rust : ramping throughput run
	mkdir -p bench/report/out
	$(K6) -e TARGET_URL=http://$(RUNTIME)-agent:$(if $(filter python,$(RUNTIME)),8001,8002)/invoke \
	  docker.io/grafana/k6:latest run --summary-export=/bench/report/out/throughput-$(RUNTIME).json /bench/k6/throughput.js; \
	  ec=$$?; [ $$ec -eq 0 ] || [ $$ec -eq 99 ] || exit $$ec

.PHONY: prime
prime: ## Throwaway priming burst per agent (discard first-touch init costs before any measured run)
	bash bench/prime/prime.sh python-agent 8001
	bash bench/prime/prime.sh rust-agent 8002

.PHONY: step-p95
step-p95: ## RUNTIME=python|rust : snapshot per-step p95 right after that runtime's bench-latency run
	mkdir -p bench/report/out
	docker run --rm --network agentbench_default -e PROM_URL=http://prometheus:9090 \
	  -v $(PWD)/bench:/bench:Z -w /bench $(PYIMG) \
	  python report/step_p95_snapshot.py $(RUNTIME) $(if $(DURATION),$(DURATION),30s) \
	  > bench/report/out/step_p95_$(RUNTIME).json
	@cat bench/report/out/step_p95_$(RUNTIME).json; echo

bench: ## Full benchmark: equivalence gate, then latency+throughput for both runtimes
	$(MAKE) cpu-baseline
	$(MAKE) equiv
	$(MAKE) bench-latency RUNTIME=python
	$(MAKE) step-p95 RUNTIME=python
	$(MAKE) bench-latency RUNTIME=rust
	$(MAKE) step-p95 RUNTIME=rust
	$(MAKE) bench-throughput RUNTIME=python
	$(MAKE) bench-throughput RUNTIME=rust
	$(MAKE) resources

.PHONY: cpu-baseline
cpu-baseline: ## Snapshot per-agent CPU-seconds baseline (post-coldstart, pre-load) for the report
	mkdir -p bench/report/out
	docker run --rm --network agentbench_default -e PROM_URL=http://prometheus:9090 \
	  -v $(PWD)/bench:/bench:Z -w /bench $(PYIMG) python report/cpu_snapshot.py > bench/report/out/cpu_baseline.json
	@cat bench/report/out/cpu_baseline.json; echo

.PHONY: resources
resources: ## Sample per-container CPU%/RSS via docker stats (belt-and-suspenders vs cAdvisor)
	bash bench/report/capture_resources.sh

.PHONY: coldstart
coldstart: ## Measure cold start (fresh container -> first healthz 200) for both agents
	bash bench/coldstart/measure.sh python-agent 8001
	bash bench/coldstart/measure.sh rust-agent 8002

.PHONY: sweep
sweep: ## CPU-vs-load sweep (stepped RPS) -> sweep.json + matplotlib charts (technical grid + blog hero chart)
	bash bench/sweep/run_sweep.sh
	docker run --rm -v $(PWD):/w:Z -w /w $(PYIMG) \
	  sh -c "pip install -q matplotlib && OUT_DIR=/w/bench/report/out SWEEP_PNG=/w/docs/assets/sweep.png SWEEP_HERO_PNG=/w/docs/assets/sweep_hero.png LATENCY_HERO_PNG=/w/docs/assets/latency_hero.png python bench/report/plot_sweep.py"

.PHONY: report benchmark
report: ## Generate docs/RESULTS.md from Prometheus + k6 + cold-start
	docker run --rm --network agentbench_default \
	  -e PROM_URL=http://prometheus:9090 -e OUT_DIR=/w/bench/report/out -e RESULTS_PATH=/w/docs/RESULTS.md \
	  -v $(PWD):/w:Z -w /w $(PYIMG) python bench/report/generate_report.py

benchmark: ## Full pipeline: up, seed, build, cold-start, prime, bench, report
	$(MAKE) up
	$(MAKE) seed
	$(MAKE) build-python
	$(MAKE) build-rust
	docker compose --env-file .env -f infra/compose.yml up -d python-agent rust-agent
	sleep 10
	$(MAKE) coldstart
	$(MAKE) prime
	$(MAKE) bench
	$(MAKE) sweep
	$(MAKE) report
	@echo "Done. See docs/RESULTS.md and Grafana at http://localhost:3000 (dashboard: Python vs Rust Agent Runtime)."
