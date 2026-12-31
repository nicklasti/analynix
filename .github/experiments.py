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

Q = [("gross_profitability", True, 0.25, "industry"), ("roe", True, 0.25, "industry"),
     ("share_change", False, 0.25, "market"), ("asset_growth", False, 0.25, "market")]
QM = [("gross_profitability", True, 0.25, "market"), ("roe", True, 0.25, "market"),
      ("share_change", False, 0.25, "market"), ("asset_growth", False, 0.25, "market")]
MOM = ("momentum", True, 1, "market")
SIZE = ("mkt_cap", True, 1, "market")
LOWVOL = ("volatility", False, 1, "market")


def w(item, weight):
    return (item[0], item[1], weight, item[3])


OLD = [("revenue", True, 1, "industry"), ("rev_growth", True, 1, "industry"), ("profit", True, 1, "industry"),
       ("profit_margin", True, 1, "industry"), ("eps", True, 1, "industry"), ("pe", False, 1, "industry"),
       ("ps", False, 1, "industry"), ("pb", False, 1, "industry")]


def scaled(items, total):
    """The same measures, weighted to add up to `total`."""
    each = total / len(items)
    return [(k, h, each, scope) for k, h, _, scope in items]


formulas = {
    "old (before)": OLD,
    "quality (now)": FORMULAS["quality"],
    "q+mom_half": Q + [w(MOM, 0.5)],
    "old1+q1": scaled(OLD, 1) + scaled(Q, 1),
    "old1+q1+mom.5": scaled(OLD, 1) + scaled(Q, 1) + [w(MOM, 0.5)],
    "old1+q1+mom1": scaled(OLD, 1) + scaled(Q, 1) + [MOM],
    "old.5+q1+mom.5": scaled(OLD, 0.5) + scaled(Q, 1) + [w(MOM, 0.5)],
    "old1+q.5+mom.5": scaled(OLD, 1) + scaled(Q, 0.5) + [w(MOM, 0.5)],
    "old1+q1+mom.5+size.5": scaled(OLD, 1) + scaled(Q, 1) + [w(MOM, 0.5), w(SIZE, 0.5)],
}
started = time.time()
result = run_experiments(universe, cache=str(cache), formulas=formulas)


def cagr(stats, key):
    value = (stats.get(key) or {}).get("cagr")
    return f"{value * 100:+5.1f}" if value is not None else "  n/a"


print(f"\n=== RESULTS ({time.time() - started:.0f}s). Yearly returns, %: A / F / top50 / all / SPY")
for name, periods in result["formulas"].items():
    parts = []
    for period in ("choose", "check", "full"):
        st = periods[period]
        r = st["regression"]
        parts.append(f"{period}: A {cagr(st, 'A')} F {cagr(st, 'F')} t50 {cagr(st, 'top')} all {cagr(st, 'all')} "
                     f"SPY {cagr(st, 'SPY')} p={r['spread_p'] if r['spread_p'] is not None else 1:.2f}")
    print(f"RESULT {name:20} | " + " | ".join(parts))
