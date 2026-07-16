"""Render CPU-vs-load charts from bench/report/out/sweep.json.

Two outputs:
  - docs/assets/sweep.png       2x2 technical panel (cores, achieved rps, p95, cpu-ms/req)
  - docs/assets/sweep_hero.png  single "achieved vs offered rps" chart, sized for a blog post

Both use a log offered-RPS axis (the ladder spans 2..1600+, linear crushes the low end) and mark
steps where the runtime produced no k6 output at all (total collapse, not just degraded — see
run_sweep.sh's `failed` flag) with an explicit red X instead of silently breaking the line.

Runs headless (Agg). Only stdlib + matplotlib.
"""
import json
import os
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT_DIR = Path(os.environ.get("OUT_DIR", "bench/report/out"))
ASSET = Path(os.environ.get("SWEEP_PNG", "docs/assets/sweep.png"))
HERO_ASSET = Path(os.environ.get("SWEEP_HERO_PNG", "docs/assets/sweep_hero.png"))
LATENCY_HERO_ASSET = Path(os.environ.get("LATENCY_HERO_PNG", "docs/assets/latency_hero.png"))
COLORS = {"python": "#3776ab", "rust": "#dea584"}


def series(rows, rt, key):
    """Non-null (offered_rps, value, std) points for a runtime, sorted by offered_rps."""
    pts = [(r["offered_rps"], r.get(key), r.get(f"{key}_std"))
           for r in rows if r["runtime"] == rt and r.get(key) is not None]
    pts.sort(key=lambda p: p[0])
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    stds = [p[2] or 0.0 for p in pts]
    return xs, ys, stds


def failed_points(rows, rt):
    """offered_rps values where the runtime produced no measurable output at all."""
    return sorted(r["offered_rps"] for r in rows
                  if r["runtime"] == rt and (r.get("failed") or r.get("achieved_rps") is None))


def mark_failures(ax, rows, rt, y):
    xs = failed_points(rows, rt)
    if not xs:
        return
    ax.scatter(xs, [y] * len(xs), marker="x", s=90, color="red", zorder=5,
               label=f"{rt} collapsed (no data)")


def plot_series(ax, rows, key, has_std=True):
    for rt in ("python", "rust"):
        xs, ys, stds = series(rows, rt, key)
        if not xs:
            continue
        if has_std and any(stds):
            ax.errorbar(xs, ys, yerr=stds, marker="o", capsize=3, label=rt, color=COLORS[rt])
        else:
            ax.plot(xs, ys, marker="o", label=rt, color=COLORS[rt])


def style_axes(ax, title):
    ax.set_title(title)
    ax.set_xlabel("offered RPS (log)")
    ax.set_xscale("log")
    ax.grid(True, alpha=0.3, which="both")


def build_grid(rows):
    fig, axes = plt.subplots(2, 2, figsize=(11, 8))

    plot_series(axes[0][0], rows, "cores_avg")
    style_axes(axes[0][0], "CPU cores (avg)")
    # Python peaks at ~0.75 cores in our runs — it collapses on single-worker concurrency limits
    # well before saturating even one core, so a "GIL ceiling" line at y=1.0 would overstate how
    # close it gets. Annotate what actually caps it instead of implying a CPU-bound story.
    axes[0][0].axhline(1.0, ls="--", color="gray", alpha=0.6)
    axes[0][0].text(0.02, 0.92, "1 core (theoretical GIL max — not what limits Python here;\n"
                     "it collapses on single-worker concurrency first)",
                     transform=axes[0][0].transAxes, fontsize=7, color="gray", va="top")

    plot_series(axes[0][1], rows, "achieved_rps")
    offered = sorted({r["offered_rps"] for r in rows})
    axes[0][1].plot(offered, offered, ls="--", color="gray", alpha=0.6, label="ideal (y=x)")
    style_axes(axes[0][1], "Achieved RPS")
    axes[0][1].set_xscale("log")
    axes[0][1].set_yscale("log")
    # y=0 is undefined on a log axis (silently dropped) — mark failures at the axis floor instead,
    # computed AFTER set_yscale so it reflects the actual log-scaled ylim, not a stale linear one.
    mark_failures(axes[0][1], rows, "python", y=axes[0][1].get_ylim()[0])

    plot_series(axes[1][0], rows, "p95_ms")
    style_axes(axes[1][0], "p95 latency (ms, log)")
    axes[1][0].set_yscale("log")
    mark_failures(axes[1][0], rows, "python", y=axes[1][0].get_ylim()[0])

    plot_series(axes[1][1], rows, "cpu_ms_per_req")
    style_axes(axes[1][1], "CPU-ms per request")

    for row in axes:
        for ax in row:
            ax.legend(fontsize=8)
    fig.suptitle("CPU vs offered load — Python vs Rust (technical detail)", fontsize=13)
    fig.tight_layout()
    return fig


def build_hero(rows):
    """Single big chart for the blog post: the throughput cliff, nothing else."""
    fig, ax = plt.subplots(figsize=(9, 6))
    for rt in ("python", "rust"):
        xs, ys, stds = series(rows, rt, "achieved_rps")
        if not xs:
            continue
        if any(stds):
            ax.errorbar(xs, ys, yerr=stds, marker="o", markersize=7, linewidth=2,
                        capsize=4, label=rt.capitalize(), color=COLORS[rt])
        else:
            ax.plot(xs, ys, marker="o", markersize=7, linewidth=2, label=rt.capitalize(),
                    color=COLORS[rt])
    offered = sorted({r["offered_rps"] for r in rows})
    ax.plot(offered, offered, ls="--", color="gray", alpha=0.6, label="ideal (achieved = offered)")

    fail_xs = failed_points(rows, "python")
    if fail_xs:
        ax.scatter(fail_xs, [1] * len(fail_xs), marker="x", s=160, color="red", zorder=5,
                   linewidths=3, label="Python: total collapse (no response)")
        for x in fail_xs:
            ax.annotate("no data\n(agent unresponsive)", xy=(x, 1), xytext=(x * 0.55, 6),
                        fontsize=9, color="red",
                        arrowprops=dict(arrowstyle="->", color="red", lw=1))

    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Offered load (requests/sec, log scale)")
    ax.set_ylabel("Achieved throughput (requests/sec, log scale)")
    ax.set_title("Throughput under load: Python vs Rust\nsame DAG, same infra, isolated mode")
    ax.grid(True, alpha=0.3, which="both")
    ax.legend(fontsize=10, loc="upper left")
    fig.tight_layout()
    return fig


def build_latency_hero(rows):
    """Standalone p95-vs-offered-load chart: the 'when does it stop being flat' story.

    Same data as the p95 subplot in the technical grid, but promoted to its own chart -- a single
    flat latency number (as in a fixed-RPS k6 run) can't show a reader where the line bends, and
    that bend is the actual decision-relevant fact.
    """
    fig, ax = plt.subplots(figsize=(9, 6))
    for rt in ("python", "rust"):
        xs, ys, stds = series(rows, rt, "p95_ms")
        if not xs:
            continue
        if any(stds):
            ax.errorbar(xs, ys, yerr=stds, marker="o", markersize=7, linewidth=2,
                        capsize=4, label=rt.capitalize(), color=COLORS[rt])
        else:
            ax.plot(xs, ys, marker="o", markersize=7, linewidth=2, label=rt.capitalize(),
                    color=COLORS[rt])

    fail_xs = failed_points(rows, "python")
    if fail_xs:
        ymax = ax.get_ylim()[1] if ax.get_ylim()[1] > 0 else 1
        ax.scatter(fail_xs, [ymax] * len(fail_xs), marker="x", s=160, color="red", zorder=5,
                   linewidths=3, label="Python: total collapse (no response)")

    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_xlabel("Offered load (requests/sec, log scale)")
    ax.set_ylabel("p95 latency (ms, log scale)")
    ax.set_title("Latency under load: Python vs Rust\nsame DAG, same infra, isolated mode")
    ax.grid(True, alpha=0.3, which="both")
    ax.legend(fontsize=10, loc="upper left")
    fig.tight_layout()
    return fig


def main():
    rows = json.loads((OUT_DIR / "sweep.json").read_text())

    fig = build_grid(rows)
    ASSET.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(ASSET, dpi=120)
    plt.close(fig)
    print(f"WROTE {ASSET}")

    hero = build_hero(rows)
    HERO_ASSET.parent.mkdir(parents=True, exist_ok=True)
    hero.savefig(HERO_ASSET, dpi=140)
    plt.close(hero)
    print(f"WROTE {HERO_ASSET}")

    latency_hero = build_latency_hero(rows)
    LATENCY_HERO_ASSET.parent.mkdir(parents=True, exist_ok=True)
    latency_hero.savefig(LATENCY_HERO_ASSET, dpi=140)
    plt.close(latency_hero)
    print(f"WROTE {LATENCY_HERO_ASSET}")


if __name__ == "__main__":
    main()
