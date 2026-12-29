"""Tests other grading formulas on the back-test's data, to find one that predicts
returns before changing the live grades.

Each formula is a list of measures, each ranked against the stock's industry (or the
whole market), averaged into a 0-100 score. Formulas are compared on 2013-2019 (to
choose) and 2020-2026 (to check, on years the choice never saw): trying many formulas
and keeping the best would otherwise just find luck.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date

from myapp.grading import MIN_PEERS, letter_grade, percentile_ranks

from .backtest import (
    BENCHMARKS, GROUPS, START, TOP_N, forward_return, load_data, mean, month_ends, month_inputs,
    next_month, performance, regression,
)

log = logging.getLogger(__name__)

SPLIT = date(2019, 12, 31)  # last month of the "choose" years

# name -> [(measure, higher is better, weight, ranked against "industry" or "market")]
FORMULAS = {
    # What the site grades on today (as far as filings allow).
    "current": [
        ("revenue", True, 1, "industry"), ("rev_growth", True, 1, "industry"), ("profit", True, 1, "industry"),
        ("profit_margin", True, 1, "industry"), ("eps", True, 1, "industry"), ("pe", False, 1, "industry"),
        ("ps", False, 1, "industry"), ("pb", False, 1, "industry"),
    ],
    # The same without the measures that reward size.
    "no_size": [
        ("rev_growth", True, 1, "industry"), ("profit_margin", True, 1, "industry"),
        ("earnings_yield", True, 1, "industry"), ("sales_yield", True, 1, "industry"), ("book_yield", True, 1, "industry"),
    ],
    "momentum": [("momentum", True, 1, "market")],
    # Quality: profitable, not bloating its balance sheet or issuing shares.
    "quality": [
        ("gross_profitability", True, 1, "industry"), ("roe", True, 1, "industry"),
        ("share_change", False, 1, "market"), ("asset_growth", False, 1, "market"),
    ],
    "value": [
        ("earnings_yield", True, 1, "industry"), ("sales_yield", True, 1, "industry"), ("book_yield", True, 1, "industry"),
    ],
    # Quality + value + momentum, each a third.
    "qvm": [
        ("gross_profitability", True, 1 / 4, "industry"), ("roe", True, 1 / 4, "industry"),
        ("share_change", False, 1 / 4, "market"), ("asset_growth", False, 1 / 4, "market"),
        ("earnings_yield", True, 1 / 3, "industry"), ("sales_yield", True, 1 / 3, "industry"),
        ("book_yield", True, 1 / 3, "industry"),
        ("momentum", True, 1, "market"),
    ],
    # The same plus steadier stocks (low volatility).
    "qvm_lowvol": [
        ("gross_profitability", True, 1 / 4, "industry"), ("roe", True, 1 / 4, "industry"),
        ("share_change", False, 1 / 4, "market"), ("asset_growth", False, 1 / 4, "market"),
        ("earnings_yield", True, 1 / 3, "industry"), ("sales_yield", True, 1 / 3, "industry"),
        ("book_yield", True, 1 / 3, "industry"),
        ("momentum", True, 1, "market"), ("volatility", False, 1, "market"),
    ],
    # Growth at a fair price, with momentum.
    "growth_momentum": [
        ("rev_growth", True, 1, "industry"), ("gross_profitability", True, 1, "industry"),
        ("momentum", True, 1, "market"), ("earnings_yield", True, 1, "industry"),
    ],
}


def score(stocks, formula):
    """{ticker: 0-100 score} for one month."""
    by_industry, by_sector = defaultdict(list), defaultdict(list)
    for stock in stocks:
        by_industry[stock.industry].append(stock)
        by_sector[stock.sector].append(stock)
    parts = defaultdict(list)  # ticker -> [(weight, percentile)]
    for key, higher, weight, scope in formula:
        have = [s for s in stocks if s.values.get(key) is not None]
        if scope == "market":
            ranks = percentile_ranks({s.name: s.values[key] for s in have}, higher)
            for name, rank in ranks.items():
                parts[name].append((weight, rank))
            continue
        done = {}
        for stock in have:
            members = [m for m in by_industry[stock.industry] if m.values.get(key) is not None]
            label = ("industry", stock.industry)
            if len(members) < MIN_PEERS:
                members = [m for m in by_sector[stock.sector] if m.values.get(key) is not None]
                label = ("sector", stock.sector)
            if len(members) < MIN_PEERS:
                members, label = have, ("market", None)
            if label not in done:
                done[label] = percentile_ranks({m.name: m.values[key] for m in members}, higher)
            parts[stock.name].append((weight, done[label][stock.name]))
    total_weight = sum(w for _, _, w, _ in formula)
    composites = {}
    for name, pairs in parts.items():
        if sum(w for w, _ in pairs) >= total_weight / 2:  # needs half the formula
            composites[name] = sum(w * p for w, p in pairs) / sum(w for w, _ in pairs)
    return percentile_ranks(composites) if composites else {}


def evaluate(history, caps, benchmark_prices, months):
    """Stats for the months given: regression, A grades, top 50, all stocks, and the top
    fifth weighted by company size (the fair match for the S&P 500)."""
    chosen = {m: history[m] for m in months if m in history}
    groups = defaultdict(list)
    spy = []
    for month, rows in chosen.items():
        rows = [r for r in rows if r[5] is not None]
        spy_return = forward_return(benchmark_prices.get("SPY"), month)
        if not rows or spy_return is None:
            continue
        spy.append(spy_return)
        groups["A"].append(mean([r[5] for r in rows if r[2] in GROUPS["A"]] or [0.0]))
        groups["F"].append(mean([r[5] for r in rows if r[2] in GROUPS["F"]] or [0.0]))
        ordered = sorted(rows, key=lambda r: -r[1])
        groups["top"].append(mean([r[5] for r in ordered[:TOP_N]]))
        groups["all"].append(mean([r[5] for r in rows]))
        fifth = ordered[: max(1, len(ordered) // 5)]
        weights = [caps[month].get(r[0], 0) for r in fifth]
        groups["top_fifth_by_size"].append(sum(w * r[5] for w, r in zip(weights, fifth)) / sum(weights) if sum(weights) else 0.0)
    result = {name: performance(values, spy) for name, values in groups.items()}
    result["SPY"] = performance(spy)
    result["regression"] = regression(chosen, lambda row: row[1])
    return result


def run_experiments(universe, end=None, cache=None, formulas=None):
    end = end or date.today()
    ciks, fundamentals, prices = load_data(universe, end, cache)
    months = [m for m in month_ends(START, end) if next_month(m) <= end]
    formulas = formulas or FORMULAS
    histories = {name: {} for name in formulas}
    caps = {}
    for month in months:
        stocks, month_caps = month_inputs(month, universe, ciks, fundamentals, prices)
        if len(stocks) < 100:
            continue
        caps[month] = month_caps
        for name, formula in formulas.items():
            scores = score(stocks, formula)
            histories[name][month] = [
                (t, s, letter_grade(s), None, None, forward_return(prices.get(t), month)) for t, s in scores.items()
            ]
        if month.month == 12:
            log.info("Grade experiments: %s done", month.year)
    benchmarks = {t: prices.get(t) for t in BENCHMARKS}
    choose = [m for m in months if m <= SPLIT]
    check = [m for m in months if m > SPLIT]
    return {
        "generated": date.today().isoformat(),
        "split": SPLIT.isoformat(),
        "formulas": {
            name: {"choose": evaluate(history, caps, benchmarks, choose), "check": evaluate(history, caps, benchmarks, check),
                   "full": evaluate(history, caps, benchmarks, months)}
            for name, history in histories.items()
        },
    }


def summary_lines(result):
    """One line per formula and period, for the log."""
    lines = []
    for name, periods in result["formulas"].items():
        for period, stats in periods.items():
            r = stats["regression"]

            def cagr(key):
                value = (stats.get(key) or {}).get("cagr")
                return f"{value * 100:+.1f}%" if value is not None else "n/a"

            lines.append(
                f"{name:16} {period:6} spread {r['spread_annual'] * 100 if r['spread_annual'] is not None else 0:+.1f}%/yr "
                f"p={r['spread_p'] if r['spread_p'] is not None else 1:.3f} IC={r['ic'] or 0:.3f} t={r['ic_t'] or 0:.1f} | "
                f"A {cagr('A')} F {cagr('F')} top50 {cagr('top')} all {cagr('all')} "
                f"top5th-by-size {cagr('top_fifth_by_size')} SPY {cagr('SPY')}"
            )
    return lines
