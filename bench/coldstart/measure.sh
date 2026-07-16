#!/usr/bin/env bash
# Measure cold start: recreate a fresh agent container, time until /healthz returns 200.
set -euo pipefail
SERVICE="$1"      # python-agent | rust-agent
PORT="$2"         # 8001 | 8002
OUT="bench/report/out/coldstart.json"
mkdir -p "$(dirname "$OUT")"

docker compose --env-file .env -f infra/compose.yml rm -sf "$SERVICE" >/dev/null 2>&1 || true
START=$(python3 -c 'import time; print(int(time.time()*1000))')
docker compose --env-file .env -f infra/compose.yml up -d "$SERVICE" >/dev/null
until curl -fsS "http://localhost:${PORT}/healthz" >/dev/null 2>&1; do
  sleep 0.1
  NOW=$(python3 -c 'import time; print(int(time.time()*1000))')
  [ $((NOW - START)) -gt 120000 ] && { echo "TIMEOUT $SERVICE" >&2; exit 1; }
done
END=$(python3 -c 'import time; print(int(time.time()*1000))')
MS=$((END - START))
python3 - "$SERVICE" "$MS" "$OUT" <<'PY'
import json, os, sys
service, ms, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
data = json.load(open(out)) if os.path.exists(out) else {}
runtime = "python" if "python" in service else "rust"
data[runtime] = ms
json.dump(data, open(out, "w"))
print(f"COLDSTART {runtime}: {ms} ms")
PY
