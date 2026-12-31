"""Test grading formulas on the saved back-test data, on a GitHub runner (commits
marked [backtest-data]). Prints A/F/S&P for 2013-2019, 2020-2026 and the whole run."""

import json
import logging
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "analynix.settings")
os.environ.setdefault("DATABASE_PATH", "/tmp/experiments.sqlite3")
import django  # noqa: E402

django.setup()
logging.basicConfig(level=logging.INFO, format="%(message)s")

from myapp.pipeline.grade_experiments import FORMULAS, run_experiments  # noqa: E402

folder = Path(sys.argv[1])
universe = {name: tuple(pair) for name, pair in json.loads((folder / "universe.json").read_text().strip().splitlines()[-1]).items()}
cache = folder / "backtest_data.pickle"
os.utime(cache)  # fresh, so load_data uses it

from myapp import grading  # noqa: E402
from myapp.pipeline import backtest  # noqa: E402
from datetime import date  # noqa: E402

ciks, fundamentals, prices = backtest.load_data(universe, date.today(), str(cache))
months = [m for m in backtest.month_ends(backtest.START, date.today()) if backtest.next_month(m) <= date.today()]
benchmarks = {t: prices.get(t) for t in backtest.BENCHMARKS}
CLASSIC = grading.CLASSIC_WEIGHTED
QUALITY = [m.key for m in grading.QUALITY_METRICS]


def mix(classic, quality, momentum):
    weights = {k: classic / len(CLASSIC) for k in CLASSIC}
    weights.update({k: quality / len(QUALITY) for k in QUALITY})
    weights["momentum"] = momentum
    return {k: v for k, v in weights.items() if v > 0}


mixes = {
    "classic only (old)": mix(1, 0, 0),
    "quality only": mix(0, 1, 0),
    "quality + mom.5": mix(0, 1, 0.5),
    "classic.5 + q + mom.5 (NEW)": mix(0.5, 1, 0.5),
    "classic.75 + q + mom.5": mix(0.75, 1, 0.5),
    "classic1 + q + mom.5": mix(1, 1, 0.5),
    "classic1 + q + mom1": mix(1, 1, 1),
}


def period_cagr(summary, key, low, high):
    points = [(m, v) for m, v in zip(summary["months"], summary["curves"][key])]
    inside = [(m, v) for m, v in points if low <= m < high]
    if len(inside) < 12:
        return None
    before = [v for m, v in points if m < low]
    start = before[-1] if before else 10000.0
    return (inside[-1][1] / start) ** (12 / len(inside)) - 1


def fmt(value):
    return f"{value * 100:+5.1f}" if value is not None else "  n/a"


lines = []
for name, weights in mixes.items():
    started = time.time()
    history = backtest.grade_history(universe, ciks, fundamentals, prices, months, weights)
    summary = backtest.summarise(history, benchmarks)
    parts = []
    for label, low, high in (("13-19", "2000", "2020-01-01"), ("20-26", "2020-01-01", "2100"), ("all", "2000", "2100")):
        parts.append(f"{label}: A {fmt(period_cagr(summary, 'A', low, high))} B {fmt(period_cagr(summary, 'B', low, high))} "
                     f"F {fmt(period_cagr(summary, 'F', low, high))} SPY {fmt(period_cagr(summary, 'SPY', low, high))}")
    r = summary["regression"]["overall"]
    last = max(history)
    top = [row[0] for row in sorted(history[last], key=lambda row: -row[1])[:15]]
    lines.append(f"RESULT {name:28} | " + " | ".join(parts) + f" | p={r['spread_p'] if r['spread_p'] is not None else 1:.2f} | {time.time() - started:.0f}s")
    lines.append(f"TOPLIST {name:27} {last}: " + " ".join(top))
    print(lines[-2]); print(lines[-1]); sys.stdout.flush()
print("=== DONE")
