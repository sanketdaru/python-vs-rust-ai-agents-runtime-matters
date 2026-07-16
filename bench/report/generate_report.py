"""Generate docs/RESULTS.md from Prometheus (agent /metrics) + k6 summaries + cold-start."""
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

PROM = os.environ.get("PROM_URL", "http://prometheus:9090")
OUT_DIR = Path(os.environ.get("OUT_DIR", "bench/report/out"))
RESULTS = Path(os.environ.get("RESULTS_PATH", "docs/RESULTS.md"))


def load_json(path, default):
    """Read a JSON file, tolerating a missing or empty/corrupt file (e.g. cpu_baseline.json left
    0-byte by a failed shell-redirected snapshot) — the report must still render."""
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return default


def q(expr):
    url = f"{PROM}/api/v1/query?" + urllib.parse.urlencode({"query": expr})
    with urllib.request.urlopen(url, timeout=30) as r:
        data = json.load(r)
    out = {}
    for res in data["data"]["result"]:
        label = res["metric"].get("runtime") or res["metric"].get("name", "?")
        out[label] = float(res["value"][1])
    return out


def k6_percentiles(runtime):
    p = OUT_DIR / f"latency-{runtime}.json"
    if not p.exists():
        return {}
    m = json.loads(p.read_text())["metrics"]["http_req_duration"]
    # k6 summary keys: avg, med, p(95), p(90), max, etc.
    return {"p50": m.get("med"), "p95": m.get("p(95)"), "max": m.get("max"), "avg": m.get("avg")}


def row(label, py, rs, unit=""):
    def f(v): return f"{v:.2f}{unit}" if isinstance(v, (int, float)) else "n/a"
    return f"| {label} | {f(py)} | {f(rs)} |"


def fnum(v, unit="", nd=2):
    return f"{v:.{nd}f}{unit}" if isinstance(v, (int, float)) else "n/a"


def sustainable_ceiling(rows, rt, threshold=1.0):
    """Highest offered_rps this runtime held with <= threshold% dropped_iterations -- the load a
    reader could actually run at, not just the first point that hasn't yet fallen over."""
    candidates = [r for r in rows if r["runtime"] == rt and not r.get("failed")
                  and r.get("dropped_pct") is not None and r["dropped_pct"] <= threshold]
    return max(candidates, key=lambda r: r["offered_rps"]) if candidates else None


def first_break_row(rows, rt, threshold=1.0):
    """Lowest offered_rps where this runtime starts shedding load (> threshold% dropped) or
    collapses outright -- where the flat part of the latency curve ends."""
    candidates = [r for r in rows if r["runtime"] == rt
                  and (r.get("failed") or (r.get("dropped_pct") is not None and r["dropped_pct"] > threshold))]
    return min(candidates, key=lambda r: r["offered_rps"]) if candidates else None


def main():
    # CPU / RSS come from each agent's OWN /metrics (process_* from /proc/self): prometheus_client's
    # ProcessCollector on Python, metrics-process on Rust. This is cgroup-independent and fair (both
    # runtimes self-measure identically) — no cAdvisor, no cgroup-namespace / storage-driver / stale-
    # container pitfalls. The `runtime` label is set by prometheus.yml, so one clean series each.
    #
    # CPU-seconds over the run = process_cpu_seconds_total counter delta (baseline -> now). `make
    # bench` records the baseline (cpu_baseline.json) post-coldstart / pre-load via cpu_snapshot.py;
    # here we read the counter again and subtract. Window-free; coldstart already reset the counter.
    cpu_now = q('process_cpu_seconds_total{runtime=~"python|rust"}')
    cpu_base = load_json(OUT_DIR / "cpu_baseline.json", {})
    # Peak RSS over the run (self-reported working set of the process).
    mem = q('max_over_time(process_resident_memory_bytes{runtime=~"python|rust"}[15m])')
    cold = load_json(OUT_DIR / "coldstart.json", {})
    res = load_json(OUT_DIR / "resources.json", {})
    sweep = load_json(OUT_DIR / "sweep.json", [])
    sweep_lines = []
    if sweep:
        def sc(v, unit=""):
            return f"{v:.2f}{unit}" if isinstance(v, (int, float)) else "n/a"
        sweep_lines = [
            "## CPU vs load (sweep)", "",
            "_Per offered-RPS step, one runtime at a time. **cores** = the agent's own "
            "`process_cpu_seconds_total` rate over a 20s steady window (>1 = multi-core / Rust rayon; "
            "Python pins ~1 = GIL); **achieved rps** falling below offered marks saturation; "
            "**cpu-ms/req** is the per-request efficiency. **dropped %** is k6 `dropped_iterations` "
            "-- requests the open-model load generator never even started because maxVUs was "
            "exhausted; **fail %** only counts requests that were sent and came back non-2xx, so it "
            "stays 0% even under full collapse if slow requests still eventually return 200 -- dropped "
            "% is what actually shows saturation. Throughput/latency from k6._", "",
            "| runtime | offered rps | achieved rps | cores avg | cores peak | cpu-ms/req | p95 ms | fail % | dropped % |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for r in sweep:
            sweep_lines.append(
                f"| {r['runtime']} | {sc(r.get('offered_rps'))} | {sc(r.get('achieved_rps'))} | "
                f"{sc(r.get('cores_avg'))} | {sc(r.get('cores_peak'))} | {sc(r.get('cpu_ms_per_req'))} | "
                f"{sc(r.get('p95_ms'))} | {sc(r.get('fail_pct'))} | {sc(r.get('dropped_pct'))} |")
        sweep_lines += ["", "![Throughput under load](assets/sweep_hero.png)", "",
                        "![CPU vs load](assets/sweep.png)", ""]
    kpy, krs = k6_percentiles("python"), k6_percentiles("rust")
    equiv = load_json(OUT_DIR / "equiv.json", None)

    # Per-step p95: snapshotted right after each runtime's own bench-latency run (step-p95 Make
    # target -> step_p95_snapshot.py), NOT a live query fired at the end of the whole pipeline. A
    # live `rate(...[5m])` query at report time used to catch whichever runtime finished the later
    # `sweep` phase last (its own saturation tail leaking hundreds/thousands of ms into this table)
    # while the other runtime's samples had already aged out of the window (-> NaN). See git history
    # for the incident; step_p95_snapshot.py's docstring has the full writeup.
    step_p95 = {
        rt: load_json(OUT_DIR / f"step_p95_{rt}.json", {}).get("p95_ms")
        for rt in ("python", "rust")
    }

    # A single flat-RPS k6 number can't show a reader where a runtime's latency stops being flat --
    # that bend is the decision-relevant fact, not the number at whatever RPS happened to be chosen.
    # Pull three points per runtime straight out of the same sweep data as "CPU vs load" below:
    # the shared light-load point (both runtimes at the same offered RPS), the highest offered RPS
    # each runtime actually held (<=1% dropped -- a load you could run at, not just "not yet dead"),
    # and the first step where it starts shedding load. All three come from the *same* sweep runs,
    # so this section and "CPU vs load" can't tell contradictory stories from different data.
    ceiling_py, ceiling_rs = sustainable_ceiling(sweep, "python"), sustainable_ceiling(sweep, "rust")
    break_py, break_rs = first_break_row(sweep, "python"), first_break_row(sweep, "rust")

    def light_load_cell(k6):
        return " / ".join(fnum(k6.get(k)) for k in ("p50", "p95", "avg", "max")) + " ms"

    def ceiling_cell(row_):
        return f"{fnum(row_['offered_rps'], ' rps', 0)} (p95 {fnum(row_['p95_ms'], ' ms')})" if row_ else "n/a"

    def break_cell(row_):
        if not row_:
            return "n/a"
        if row_.get("failed"):
            return f"{fnum(row_['offered_rps'], ' rps', 0)} (total collapse)"
        return (f"{fnum(row_['offered_rps'], ' rps', 0)} "
                f"({fnum(row_['dropped_pct'], '%')} dropped, p95 {fnum(row_['p95_ms'], ' ms')})")

    latency_lines = [
        "## Latency under load", "",
        "_A single fixed-RPS number can't show where a runtime's latency stops being flat. These "
        "points are pulled from the same offered-RPS sweep as the **CPU vs load** table below, not a "
        "separate run -- so this section and that one always agree. **light load** is both runtimes "
        "at the same offered 10 rps (k6 p50/p95/avg/max, client-side). **sustainable ceiling** is the "
        "highest offered rps each runtime held with <=1% of requests dropped by the load generator -- "
        "a load you could actually run at, not just the first point that hasn't yet fallen over. "
        "**breaks by** is the first step past that where it starts shedding load._", "",
        "| Runtime | light load (10 rps, k6 p50/p95/avg/max) | sustainable ceiling | breaks by |",
        "|---|---|---|---|",
        f"| python | {light_load_cell(kpy)} | {ceiling_cell(ceiling_py)} | {break_cell(break_py)} |",
        f"| rust | {light_load_cell(krs)} | {ceiling_cell(ceiling_rs)} | {break_cell(break_rs)} |",
        "",
    ]
    if sweep:
        latency_lines += ["![Latency under load](assets/latency_hero.png)", ""]

    # RSS: prefer the self-reported process peak (process_resident_memory_bytes); fall back to the
    # `docker stats` post-load sample (resources.json) if the agents weren't scraped.
    def rss_mib(rt):
        v = mem.get(rt)
        if v:
            return v / 1048576
        if res.get(rt, {}).get("rss_bytes"):
            return res[rt]["rss_bytes"] / 1048576
        return None

    def cpu_seconds(rt):
        now, base = cpu_now.get(rt), cpu_base.get(rt)
        if now is None or base is None:
            return None
        delta = now - base
        # A negative delta means the counter reset between baseline and report (agent recreated) —
        # the two samples straddle a restart, so the over-run figure is meaningless. Report n/a.
        return delta if delta >= 0 else None

    lines = [
        "# Python vs Rust Agentic Runtime — Results", "",
        "_Generated from Prometheus (agent `/metrics`) + k6. Isolated mode unless noted._", "",
        "## Equivalence gate", "",
        "_`make equiv` result — both runtimes must produce equivalent output on the same fixed-seed "
        "request (isolated mode) for the numbers below to be trustworthy. Missing means `equiv.json` "
        "wasn't found — the gate may not have run._", "",
    ]
    if equiv is None:
        lines.append("**NOT RUN** — no `equiv.json` found; results below are unverified.")
    elif equiv.get("status") == "ok":
        tol = equiv.get("float_tolerance")
        tol_str = f"{tol:.0e}" if isinstance(tol, (int, float)) else "n/a"
        lines.append(f"**PASSED** — {equiv.get('findings')} findings match "
                      f"(chunk_ids + sources identical, scores within {tol_str}, "
                      f"summaries equal).")
    else:
        lines.append(f"**FAILED** ({equiv.get('status')}) — results below are NOT trustworthy:")
        for e in equiv.get("errors", []):
            lines.append(f"- {e}")
    lines += [""]
    lines += latency_lines
    lines += [
        "## Per-step p95 (Prometheus histogram, ms)", "",
        "_Snapshotted immediately after each runtime's own bench-latency run (`make step-p95`), not a "
        "query fired at the end of the whole pipeline -- see comment in `generate_report.py` for why "
        "that used to produce a NaN/leaked-saturation pair instead of a real number._", "",
        "| Runtime | p95 step latency |", "|---|---|",
        f"| python | {fnum(step_p95.get('python'), ' ms')} |",
        f"| rust | {fnum(step_p95.get('rust'), ' ms')} |", "",
        "## Resource usage (self-reported process metrics)", "",
        "_Both figures come from each agent's own `/metrics` (`process_*` from `/proc/self`) — "
        "cgroup-independent and fair (both runtimes self-measure identically). **CPU-seconds (over "
        "run)** = `process_cpu_seconds_total` counter delta from a post-coldstart baseline to report "
        "time: total CPU (all threads) each runtime burned serving the load. Note Rust parallelises "
        "CPU work across cores (rayon) while Python is single-threaded (GIL), so under saturation "
        "Rust may spend more total CPU to win on latency. **RSS** = peak `process_resident_memory_bytes` "
        "over the run._", "",
        "| Metric | Python | Rust |", "|---|---|---|",
        row("CPU-seconds (over run)", cpu_seconds("python"), cpu_seconds("rust"), " s"),
        row("RSS (MiB)", rss_mib("python"), rss_mib("rust"), " MiB"), "",
        "## Cold start (ms)", "",
        "| Runtime | Cold start |", "|---|---|",
        f"| python | {cold.get('python', 'n/a')} ms |",
        f"| rust | {cold.get('rust', 'n/a')} ms |", "",
    ]
    lines += sweep_lines
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text("\n".join(lines))
    print(f"WROTE {RESULTS}")


if __name__ == "__main__":
    main()
