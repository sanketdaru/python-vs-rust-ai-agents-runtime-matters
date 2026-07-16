"""Print per-agent process CPU-seconds baseline as JSON: {"python": s, "rust": s}.

Queries `process_cpu_seconds_total{runtime=...}` — self-reported by each agent from /proc/self
(prometheus_client's ProcessCollector on Python, metrics-process on Rust). Recorded at the start of
`make bench` (post-coldstart, pre-load) so generate_report.py can report CPU-seconds *over the run*
as a counter delta. One clean series per runtime — no cgroup namespace, storage-driver, or
container-incarnation ambiguity (unlike cAdvisor). Emits {} if the agents aren't scraped yet.
"""
import json
import os
import urllib.parse
import urllib.request

PROM = os.environ.get("PROM_URL", "http://prometheus:9090")
EXPR = 'process_cpu_seconds_total{runtime=~"python|rust"}'


def main():
    url = f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": EXPR})
    with urllib.request.urlopen(url, timeout=30) as r:
        result = json.load(r)["data"]["result"]
    out = {s["metric"]["runtime"]: float(s["value"][1])
           for s in result if s["metric"].get("runtime") in ("python", "rust")}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
