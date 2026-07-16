"""Snapshot per-step p95 (agent_step_seconds) immediately after one runtime's bench-latency run.

generate_report.py used to compute this with a single `rate(...[5m])` query fired at the very end
of the whole pipeline (after `sweep`, which runs python's full RPS ladder then rust's). Because the
pipeline is sequential, that 5m window always ended up sampling whichever runtime finished sweep
last (rust) at its own saturation tail (p95 in the thousands of ms) while the other runtime's
samples had already aged out of the window (rate() over an empty window -> NaN). The number had no
relationship to the bench-latency run it was labeled after.

Fix: snapshot p95 right here, right after that runtime's bench-latency k6 run finishes and before
anything else touches its /metrics. Sleeps for 2x the Prometheus scrape_interval (5s -> 10s) so the
last requests' buckets are guaranteed to have been scraped, then queries a window sized to the
k6 run's own duration (plus slack) -- never a window that can reach back into an unrelated phase.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

PROM = os.environ.get("PROM_URL", "http://prometheus:9090")
SCRAPE_SETTLE_S = 10


def parse_duration_s(s: str) -> int:
    s = s.strip()
    if s.endswith("ms"):
        return max(1, int(s[:-2]) // 1000)
    if s.endswith("s"):
        return int(s[:-1])
    if s.endswith("m"):
        return int(s[:-1]) * 60
    return int(s)


def main():
    runtime = sys.argv[1]
    duration_s = parse_duration_s(sys.argv[2]) if len(sys.argv) > 2 else 30
    window_s = max(duration_s + SCRAPE_SETTLE_S, 20)

    time.sleep(SCRAPE_SETTLE_S)

    expr = (
        f'histogram_quantile(0.95, sum by (le) '
        f'(rate(agent_step_seconds_bucket{{runtime="{runtime}"}}[{window_s}s])))'
    )
    url = f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    with urllib.request.urlopen(url, timeout=30) as r:
        data = json.load(r)
    result = data["data"]["result"]
    p95_s = float(result[0]["value"][1]) if result else None
    p95_ms = p95_s * 1000 if p95_s is not None and p95_s == p95_s else None  # NaN check

    print(json.dumps({"runtime": runtime, "p95_ms": p95_ms, "window_s": window_s}))


if __name__ == "__main__":
    main()
