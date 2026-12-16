"""Charts for the report from a load test result (runner/loadtest.py --out).

    pip install -r runner/requirements-charts.txt
    python3 -m runner.loadtest_charts loadtest-20261216-101500.json      # PNGs next to the JSON file
    python3 -m runner.loadtest_charts results.json --out docs/report/img --format svg

It writes:

    <name>-latency.png    per language, the median run and the p95 run, each split into wait and run time
    <name>-timeline.png   every run's total time by when its result came back, and the running workers below it
                          (the second panel only for a test on AWS, which records the workers)
    <name>-table.md       the summary table, to paste into the report

The latency chart and the first panel need the per-run rows ("runs") that the load test saves since this
script was added; an older result only gets the table.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional

from .loadtest import percentile, table_text

# The default validated categorical slots (light mode), in fixed order; text and grid stay neutral.
SERIES = ["#257de0", "#f47230", "#00b894"]
TEXT, TEXT_2, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
LANGUAGE_NAMES = {"python": "Python", "java": "Java", "cpp": "C++"}


def _name(language: str) -> str:
    return LANGUAGE_NAMES.get(language, language)


def _plt():
    try:
        import matplotlib
    except ImportError:
        sys.exit("The charts need matplotlib: pip install -r runner/requirements-charts.txt")
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.size": 10, "text.color": TEXT, "axes.labelcolor": TEXT_2, "axes.edgecolor": GRID,
        "xtick.color": TEXT_2, "ytick.color": TEXT_2, "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True,
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "legend.frameon": False,
    })
    return plt


def at_rank(rows: List[Dict], p: float) -> Optional[Dict]:
    """The run whose total time is the p-th percentile (nearest rank), so its wait and run add up to it."""
    if not rows:
        return None
    total = percentile([r["totalMs"] for r in rows], p)
    return next(r for r in rows if r["totalMs"] == total)


def latency_chart(result: Dict, path: str):
    plt = _plt()
    runs = result["runs"]
    languages = [lang for lang in result["byLanguage"] if any(r["language"] == lang for r in runs)]
    labels, waits, work = [], [], []
    for lang in languages:
        rows = [r for r in runs if r["language"] == lang]
        for tag, p in (("median", 50), ("p95", 95)):
            run = at_rank(rows, p)
            labels.append(f"{_name(lang)}  {tag}")
            waits.append(run["waitMs"] / 1000)
            work.append(run["runMs"] / 1000)

    fig, ax = plt.subplots(figsize=(7.5, 0.55 * len(labels) + 1.4))
    y = list(range(len(labels)))[::-1]
    # Wait first (from the axis), then run; a white edge leaves a 2 px gap between the segments.
    ax.barh(y, waits, height=0.6, color=SERIES[0], edgecolor=SURFACE, linewidth=2, label="Waiting in the queue")
    ax.barh(y, work, left=waits, height=0.6, color=SERIES[1], edgecolor=SURFACE, linewidth=2,
            label="Building and running the tests")
    for yi, w, r in zip(y, waits, work):
        ax.text(w + r + max(waits[i] + work[i] for i in range(len(y))) * 0.01, yi, f"{w + r:.1f} s",
                va="center", fontsize=9, color=TEXT)
    ax.set_yticks(y, labels)
    ax.tick_params(axis="y", length=0)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("Seconds from Run click to result")
    ax.set_xlim(0, max(a + b for a, b in zip(waits, work)) * 1.12)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, fontsize=9)
    fig.suptitle(_title(result), x=0.02, ha="left", fontsize=11, color=TEXT, y=0.995)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def timeline_chart(result: Dict, path: str):
    plt = _plt()
    runs = result["runs"]
    timeline = (result.get("workers") or {}).get("timeline") or []
    panels = 2 if timeline else 1
    fig, axes = plt.subplots(panels, 1, figsize=(7.5, 4.2 if panels == 1 else 5.6), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1.4][:panels]}, squeeze=False)
    top = axes[0][0]
    for i, lang in enumerate(result["byLanguage"]):
        rows = [r for r in runs if r["language"] == lang]
        if not rows:
            continue
        ok = [r for r in rows if r["passed"]]
        bad = [r for r in rows if not r["passed"]]
        top.scatter([_done_at(r) for r in ok], [r["totalMs"] / 1000 for r in ok], s=22, color=SERIES[i % 3],
                    edgecolors=SURFACE, linewidths=1, label=_name(lang), zorder=3)
        if bad:
            top.scatter([_done_at(r) for r in bad], [r["totalMs"] / 1000 for r in bad], s=30, marker="x",
                        color=SERIES[i % 3], linewidths=1.5, label=f"{_name(lang)} (failed)", zorder=3)
    top.set_ylabel("Seconds to result")
    top.set_ylim(bottom=0)
    top.legend(loc="lower left", bbox_to_anchor=(0, 1.0), fontsize=9, ncol=4, handletextpad=0.2)
    fig.suptitle(_title(result), x=0.02, ha="left", fontsize=11, color=TEXT)
    bottom = top
    if timeline:
        bottom = axes[1][0]
        xs = [w["s"] for w in timeline]
        bottom.step(xs, [w["running"] for w in timeline], where="post", color=TEXT, linewidth=2, label="Running")
        bottom.step(xs, [w["desired"] for w in timeline], where="post", color=TEXT_2, linewidth=1.5,
                    linestyle=(0, (4, 3)), label="Wanted by scaling")
        bottom.set_ylabel("Workers")
        bottom.set_ylim(0, max(max(w["desired"], w["running"]) for w in timeline) + 1)
        bottom.yaxis.get_major_locator().set_params(integer=True)
        bottom.legend(loc="lower left", bbox_to_anchor=(0, 1.0), fontsize=9, ncol=2)
    bottom.set_xlabel("Seconds since the test started (when the result came back)")
    bottom.set_xlim(left=0)
    fig.tight_layout()
    fig.savefig(path, dpi=200)
    plt.close(fig)


def _done_at(row: Dict) -> float:
    return row["queuedS"] + row["totalMs"] / 1000


def _title(result: Dict) -> str:
    where = "on AWS" if result.get("mode") not in (None, "local") else "locally"
    return f"{result['queued']} runs {where}, {result['runsPerLanguage']} per language, in {result['seconds']} s"


def write_all(result: Dict, out_dir: str, name: str, fmt: str = "png") -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    written = []
    table = os.path.join(out_dir, f"{name}-table.md")
    with open(table, "w") as f:
        f.write(table_text(result) + "\n")
    written.append(table)
    if result.get("runs"):
        for kind, draw in (("latency", latency_chart), ("timeline", timeline_chart)):
            path = os.path.join(out_dir, f"{name}-{kind}.{fmt}")
            draw(result, path)
            written.append(path)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m runner.loadtest_charts", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("result", help="JSON file saved by the load test")
    parser.add_argument("--out", help="folder for the charts (default: next to the JSON file)")
    parser.add_argument("--format", choices=("png", "svg"), default="png")
    args = parser.parse_args(argv)
    with open(args.result) as f:
        result = json.load(f)
    name = os.path.splitext(os.path.basename(args.result))[0]
    written = write_all(result, args.out or os.path.dirname(os.path.abspath(args.result)), name, args.format)
    if not result.get("runs"):
        print("This result has no per-run rows, so only the table was written. Run the load test again "
              "with the current runner/loadtest.py for the charts.", file=sys.stderr)
    for path in written:
        print(path)


if __name__ == "__main__":
    main()
