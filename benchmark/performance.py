"""Time repeated runs against the ten acceptance sites on this computer.

    python -m benchmark.performance

Each run is a separate `python -m autolead` process. These are timings of local
fictional websites; they say nothing about real dealership websites.
"""

import json
import math
import platform
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from benchmark.acceptance_sites import SITES
from benchmark.run import ROOT, run_tool
from benchmark.server import Site

# Runs per site in each mode.
PLAN = {"discovery": 3, "form-test": 3, "submit": 5}


def percentile(values: list[float], percent: int) -> float:
    """Nearest rank: the smallest value with at least this share at or below it."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(percent / 100 * len(ordered)) - 1)]


def statistics_for(values: list[float]) -> dict:
    return {
        "min_s": min(values), "median_s": round(statistics.median(values), 2),
        "average_s": round(statistics.fmean(values), 2), "p95_s": percentile(values, 95),
        "max_s": max(values),
    }


def summarize(runs: list[dict]) -> dict:
    timed = [r for r in runs if r["duration_s"] is not None]
    timeouts = [r for r in runs
                if r["outcome"] == "HUNG" or "timeout" in str(r["reason"]).lower()]
    return {
        "sample_size": len(runs),
        "tool_duration": statistics_for([r["duration_s"] for r in timed]),
        "whole_command": statistics_for([r["wall_s"] for r in timed]),
        "timeouts": len(timeouts),
        "outcomes": dict(Counter(r["outcome"] for r in runs)),
    }


def main() -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = ROOT / "reports" / "benchmark" / f"performance-{stamp}"
    result = {
        "environment": "local-simulated",
        "machine": f"{platform.system()} {platform.release()}, Python {platform.python_version()}",
        "browser": "headless Chromium (Playwright)", "runs_are": "one at a time",
        "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "modes": {},
    }
    for mode, repeats in PLAN.items():
        runs = []
        for repeat in range(repeats):
            for name, handler in SITES.items():
                site = Site(handler)
                try:
                    run = run_tool(site.url, site.address, folder / mode,
                                   f"perf-{stamp}-{repeat}", mode)
                finally:
                    site.close()
                runs.append(run | {"site": name})
                print(f"{mode:10} {repeat + 1} {name:10} {run['outcome']:16} {run['duration_s']}",
                      flush=True)
        result["modes"][mode] = summarize(runs) | {
            "median_by_site_s": {
                name: round(statistics.median(
                    [r["duration_s"] for r in runs
                     if r["site"] == name and r["duration_s"] is not None]), 2)
                for name in SITES
            },
        }
        print(mode, json.dumps(result["modes"][mode]), flush=True)
    out = Path(__file__).parent / "results" / "performance.json"
    out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print("saved", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
