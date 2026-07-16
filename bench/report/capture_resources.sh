#!/usr/bin/env bash
# Capture per-container CPU%% + RSS via `docker stats` (point-in-time, run post-load).
# Belt-and-suspenders alongside cAdvisor (which works on native Linux docker / Docker Desktop): sample the
# docker engine directly on the host and write resources.json for the report generator.
set -euo pipefail
OUT="bench/report/out/resources.json"
mkdir -p "$(dirname "$OUT")"

TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}}' > "$TMP"

python3 - "$OUT" "$TMP" <<'PY'
import json, re, sys

out, stats_file = sys.argv[1], sys.argv[2]
UNITS = {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12,
         "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}


def to_bytes(tok):
    m = re.match(r"([\d.]+)\s*([a-zA-Z]+)", tok)
    if not m:
        return None
    return float(m.group(1)) * UNITS.get(m.group(2).lower(), 1)


data = {}
for line in open(stats_file):
    parts = line.split()
    if len(parts) < 3:
        continue
    name = parts[0]
    runtime = "python" if "python-agent" in name else "rust" if "rust-agent" in name else None
    if runtime is None:
        continue
    cpu = float(parts[1].rstrip("%"))
    rss = to_bytes(parts[2])  # first token of "326.8MB / 7.71GB"
    data[runtime] = {"cpu_pct": cpu, "rss_bytes": rss}

json.dump(data, open(out, "w"))
for rt, v in data.items():
    print(f"RESOURCES {rt}: cpu={v['cpu_pct']:.1f}% rss={v['rss_bytes']/1048576:.1f} MiB")
PY
