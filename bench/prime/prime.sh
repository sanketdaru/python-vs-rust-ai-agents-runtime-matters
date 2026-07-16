#!/usr/bin/env bash
# Throwaway priming burst against one freshly (re)started agent. Discards a real k6 traffic burst
# so first-touch costs (DB/MinIO pool creation, lazy imports, TCP/connection-pool warm-up) land here
# instead of inside a measured window (bench-latency, bench-throughput, sweep's first step). Also
# used to warm shared infra (Postgres/MinIO) symmetrically for both runtimes before either is
# measured — priming python then rust here, back-to-back, means neither runtime gets a "for free"
# warm-infra advantage from running second.
set -uo pipefail
cd "$(dirname "$0")/../.."   # repo root

SERVICE="$1"   # python-agent | rust-agent
PORT="$2"      # 8001 | 8002
RATE="${PRIME_RATE:-10}"
DURATION="${PRIME_DURATION:-10s}"
TARGET="http://$SERVICE:$PORT/invoke"

echo ">>> priming $SERVICE @ ${RATE}rps for $DURATION (discarded)" >&2
docker run --rm --user 0 --cpuset-cpus="${K6_CPUSET:-4-5}" --network agentbench_default \
  -v "$(pwd)/bench:/bench:Z" \
  -e TARGET_URL="$TARGET" -e RATE="$RATE" -e DURATION="$DURATION" \
  docker.io/grafana/k6:latest run /bench/k6/latency.js >/dev/null 2>&1 || true
