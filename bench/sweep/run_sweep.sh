#!/usr/bin/env bash
# Stepped CPU-vs-load sweep. Per runtime x offered-RPS: a discarded warmup, then a measured k6 window
# during which a sampler reads the agent's own process_cpu_seconds_total from /metrics. Emits
# bench/report/out/sweep.json. Run against an already-up compose stack.
#
# NOT set -e: a k6 threshold breach (exit 99) is expected under saturation and must not abort.
set -uo pipefail
cd "$(dirname "$0")/../.."   # repo root

# Python's collapse point is already inside 150 rps (it fails to produce any k6 output at 150 —
# see sweep.json "achieved_rps": null rows), so extending its ladder further just burns time waiting
# on a dead agent. Rust never saturates through 150 rps (achieved == offered, cores_avg still <0.5 on
# a 4-core cpuset), so its ladder goes further to actually find a degradation point.
# Override per-runtime via SWEEP_RATES_PYTHON / SWEEP_RATES_RUST, or both at once via SWEEP_RATES.
PYTHON_RATES="${SWEEP_RATES_PYTHON:-${SWEEP_RATES:-2 5 10 25 50 100 150}}"
RUST_RATES="${SWEEP_RATES_RUST:-${SWEEP_RATES:-2 5 10 25 50 100 150 250 400 600 900 1200 1600}}"
WARMUP="${SWEEP_WARMUP:-5s}"
MEASURE_S="${SWEEP_MEASURE_S:-20}"
# Repeat each (runtime, rate) step this many times and report mean +/- stdev, so a blog chart can
# show error bars instead of single noisy samples (e.g. the rps=2 cores_avg dip was plausibly just
# cold-start jitter on one sample). Default 3 so publication runs get real error bars out of the box;
# override down to 1 for a quick/dev sweep.
REPEATS="${SWEEP_REPEATS:-3}"
[ "$REPEATS" -ge 1 ] 2>/dev/null || REPEATS=1   # 0/negative would empty repsfile -> aggregate() IndexError
OUT="bench/report/out/sweep.json"
STEP="bench/report/out/step.json"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$(dirname "$OUT")"

# k6 pinned to cores 4-5 (agents on 0-3, deps on 6-7 via compose cpuset) so the load generator
# doesn't contend with the agent-under-test.
K6="docker run --rm --user 0 --cpuset-cpus=${K6_CPUSET:-4-5} --network agentbench_default -v $(pwd)/bench:/bench:Z"
K6IMG="docker.io/grafana/k6:latest"

metrics_cpu() {  # $1 = host port -> prints process_cpu_seconds_total value (empty on failure)
  curl -sL --max-time 5 "http://localhost:$1/metrics" \
    | awk '/^process_cpu_seconds_total /{print $2; exit}'
}

drain_backlog() {  # $1 = host port -> block until a probe request comes back fast twice in a row
  # A fixed sleep can't tell "healthy" from "still paying down a saturation-step backlog" -- probe
  # real /invoke latency instead of guessing a duration. Capped so a genuinely dead agent (e.g. the
  # python 150rps step, which never recovers) doesn't hang the sweep.
  local port="$1" waited=0 ok=0 t0 t1 ms code
  while [ "$waited" -lt 30 ]; do
    t0=$(date +%s%3N)
    code=$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' -X POST "http://localhost:$port/invoke" \
      -H 'Content-Type: application/json' -d '{"query":"what is this repo about?"}' 2>/dev/null)
    t1=$(date +%s%3N); ms=$((t1 - t0))
    # Require both fast AND a real 200 -- a refused/dead connection also returns fast, and without
    # the status check that misread "connection refused" as "drained and healthy."
    if [ "$ms" -lt 1500 ] && [ "$code" = "200" ]; then
      ok=$((ok + 1))
      [ "$ok" -ge 2 ] && return 0
    else
      ok=0
    fi
    sleep 1; waited=$((waited + 1))
  done
  echo "  drain timeout after ${waited}s on port $port (backlog may still be draining)" >&2
}

run_one() {  # $1=runtime $2=port $3=rate -> prints one measured-step row (JSON) to stdout
  local rt="$1" port="$2" rate="$3" target="http://$rt-agent:$port/invoke"
  echo ">>> $rt @ ${rate}rps: warmup $WARMUP" >&2
  $K6 -e TARGET_URL="$target" -e RATE="$rate" -e DURATION="$WARMUP" \
      $K6IMG run /bench/k6/latency.js >/dev/null 2>&1 || true

  echo ">>> $rt @ ${rate}rps: measure ${MEASURE_S}s" >&2
  local samplefile="$TMP/samples"; : > "$samplefile"; rm -f "$TMP/stop"
  ( while [ ! -f "$TMP/stop" ]; do
      printf '%s %s\n' "$(date +%s%3N)" "$(metrics_cpu "$port")" >> "$samplefile"
      sleep 2
    done ) &
  local sampler=$!

  rm -f "$STEP"
  $K6 -e TARGET_URL="$target" -e RATE="$rate" -e DURATION="${MEASURE_S}s" \
      $K6IMG run --summary-export="/bench/report/out/step.json" /bench/k6/latency.js \
      >/dev/null 2>&1; ec=$?
  [ $ec -eq 0 ] || [ $ec -eq 99 ] || echo "  k6 exit $ec (continuing)" >&2
  touch "$TMP/stop"; wait "$sampler" 2>/dev/null; rm -f "$TMP/stop"

  SAMPLES="$samplefile" STEP="$STEP" RT="$rt" RATE="$rate" MS="$MEASURE_S" python3 - <<'PY'
import json, os
rt = os.environ["RT"]; rate = float(os.environ["RATE"]); ms = float(os.environ["MS"])
pts = []
for line in open(os.environ["SAMPLES"]):
    parts = line.split()
    if len(parts) == 2:
        try:
            pts.append((int(parts[0]) / 1000.0, float(parts[1])))
        except ValueError:
            pass
row = {"runtime": rt, "offered_rps": rate, "measure_s": ms,
       "cores_avg": None, "cores_peak": None, "cpu_ms_per_req": None,
       "achieved_rps": None, "p95_ms": None, "fail_pct": None,
       "dropped_iterations": None, "dropped_pct": None}
dc = None
if len(pts) >= 2:
    (t0, c0), (t1, c1) = pts[0], pts[-1]
    dt, dc = t1 - t0, c1 - c0
    if dt > 0 and dc >= 0:
        row["cores_avg"] = round(dc / dt, 4)
    peak = 0.0
    for (ta, ca), (tb, cb) in zip(pts, pts[1:]):
        if tb > ta and cb >= ca:
            peak = max(peak, (cb - ca) / (tb - ta))
    row["cores_peak"] = round(peak, 4)
try:
    m = json.load(open(os.environ["STEP"]))["metrics"]
    reqs = m["http_reqs"]["count"]
    row["achieved_rps"] = round(reqs / ms, 2)
    row["p95_ms"] = round(m["http_req_duration"].get("p(95)", 0.0), 2)
    row["fail_pct"] = round(m.get("http_req_failed", {}).get("value", 0.0) * 100, 2)
    # dropped_iterations = requests the open-model executor never even started (maxVUs exhausted
    # under overload) -- distinct from a slow-but-served request. fail_pct alone stays 0% even
    # under full collapse since dropped iterations never reach http_req_failed at all.
    dropped = m.get("dropped_iterations", {}).get("count", 0)
    row["dropped_iterations"] = dropped
    if reqs + dropped:
        row["dropped_pct"] = round(dropped / (reqs + dropped) * 100, 2)
    if dc is not None and reqs:
        row["cpu_ms_per_req"] = round(dc / reqs * 1000, 3)
except Exception:
    pass
print(json.dumps(row))
PY
}

aggregate() {  # $1 = path to newline-delimited row JSON -> prints one aggregated row (mean +/- std)
  # NB: read the file via REPS_FILE/open(), not sys.stdin — `python3 -` already consumes stdin to
  # read *this heredoc* as the program source, so sys.stdin is EOF by the time the script body runs.
  REPS_FILE="$1" python3 - <<'PY'
import json, os, statistics as st
with open(os.environ["REPS_FILE"]) as f:
    reps = [json.loads(l) for l in f if l.strip()]
out = dict(reps[0])
out["runs"] = len(reps)
for key in ("cores_avg", "cores_peak", "cpu_ms_per_req", "achieved_rps", "p95_ms", "fail_pct",
            "dropped_iterations", "dropped_pct"):
    vals = [r[key] for r in reps if r.get(key) is not None]
    if not vals:
        out[key] = None
        continue
    out[key] = round(sum(vals) / len(vals), 4)
    out[f"{key}_std"] = round(st.pstdev(vals), 4) if len(vals) > 1 else 0.0
out["failed"] = out.get("achieved_rps") is None
print(json.dumps(out))
PY
}

: > "$OUT.tmp"; echo "[" >> "$OUT.tmp"
first=1
for rt in python rust; do
  if [ "$rt" = python ]; then port=8001; rates="$PYTHON_RATES"; else port=8002; rates="$RUST_RATES"; fi
  # Safety net for a standalone `make sweep` (the full `make benchmark` pipeline already runs
  # `make prime` for both runtimes before this script starts, so this is normally a fast no-op cost
  # -- but running it again here makes `make sweep` correct in isolation too, and keeps the ladder's
  # first rate step from being the first real traffic this process has ever seen).
  bash bench/prime/prime.sh "$rt-agent" "$port"
  for rate in $rates; do
    repsfile="$TMP/reps.jsonl"; : > "$repsfile"
    for i in $(seq 1 "$REPEATS"); do
      [ "$REPEATS" -gt 1 ] && echo ">>> $rt @ ${rate}rps: rep $i/$REPEATS" >&2
      run_one "$rt" "$port" "$rate" >> "$repsfile"
    done
    row=$(aggregate "$repsfile")
    if [ "$first" = 1 ]; then first=0; else echo "," >> "$OUT.tmp"; fi
    printf '  %s' "$row" >> "$OUT.tmp"
    echo "  -> $row" >&2
    drain_backlog "$port"   # block until backlog from this step has actually drained
  done
done
printf '\n]\n' >> "$OUT.tmp"
mv "$OUT.tmp" "$OUT"
rm -f "$STEP"
echo "WROTE $OUT" >&2
