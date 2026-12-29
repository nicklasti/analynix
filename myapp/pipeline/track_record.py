"""Saves the weekly grade snapshot, works out the live record from the snapshots, and
runs the back-test (pipeline/backtest.py). Results go in SiteFact "track_record"."""

import logging
from collections import defaultdict
from datetime import date

from myapp.grading import NO_GRADE
from myapp.models import GradeSnapshot, SiteFact, StockInfo, StockSummary

from .backtest import BENCHMARKS, GROUPS, MIN_MKT_CAP, TOP_N, mean, performance, run_backtest

log = logging.getLogger(__name__)


def benchmark_prices():
    """Latest closes of the index funds from Yahoo."""
    import yfinance as yf

    frame = yf.download(list(BENCHMARKS), period="5d", interval="1d", auto_adjust=False, progress=False)
    closes = {}
    for ticker in BENCHMARKS:
        try:
            series = frame["Close"][ticker].dropna()
        except KeyError:
            continue
        if len(series):
            closes[ticker] = float(series.iloc[-1])
    return closes


def take_snapshot(on=None):
    """Save today's overall grades and prices (once a day)."""
    on = on or date.today()
    if GradeSnapshot.objects.filter(taken=on).exists():
        return 0
    prices = dict(StockInfo.objects.filter(stock_price__gt=0).values_list("name", "stock_price"))
    rows = [
        GradeSnapshot(taken=on, name=name, overall_score=score, overall_grade=grade, price=prices.get(name), mkt_cap=cap)
        for name, score, grade, cap in StockSummary.objects.exclude(overall_grade=NO_GRADE).values_list(
            "name", "overall_score", "overall_grade", "mkt_cap"
        )
        if prices.get(name)
    ]
    rows += [GradeSnapshot(taken=on, name=t, price=p) for t, p in benchmark_prices().items()]
    GradeSnapshot.objects.bulk_create(rows, batch_size=1000, ignore_conflicts=True)
    log.info("Track record: saved %d grades for %s", len(rows), on)
    return len(rows)


def live_record():
    """How each grade group did from one snapshot to the next, compounded, vs the indexes."""
    dates = sorted(GradeSnapshot.objects.values_list("taken", flat=True).distinct())
    if len(dates) < 2:
        return {"since": dates[0].isoformat() if dates else None, "periods": 0}
    snaps = defaultdict(dict)
    for taken, name, grade, score, price, cap in GradeSnapshot.objects.values_list(
        "taken", "name", "overall_grade", "overall_score", "price", "mkt_cap"
    ):
        snaps[taken][name] = (grade, score, price, cap)
    groups = {name: [] for name in GROUPS}
    groups["top"], groups["all"] = [], []
    bench = {t: [] for t in BENCHMARKS}
    ends = []
    for start, end in zip(dates, dates[1:]):
        before, after = snaps[start], snaps[end]
        if any(t not in before or t not in after for t in BENCHMARKS):
            continue
        rows = []
        for name, (grade, score, price, cap) in before.items():
            if name in BENCHMARKS or not price or (cap or 0) < MIN_MKT_CAP or name not in after or not after[name][2]:
                continue
            rows.append((grade, score or 0, after[name][2] / price - 1))
        if not rows:
            continue
        ends.append(end.isoformat())
        for group, letters in GROUPS.items():
            returns = [r for g, _, r in rows if g in letters]
            groups[group].append(mean(returns) if returns else 0.0)
        groups["top"].append(mean([r for _, _, r in sorted(rows, key=lambda row: -row[1])[:TOP_N]]))
        groups["all"].append(mean([r for _, _, r in rows]))
        for t in BENCHMARKS:
            bench[t].append(after[t][2] / before[t][2] - 1)

    def total(returns):
        growth = 1.0
        for r in returns:
            growth *= 1 + r
        return growth - 1

    spy = bench["SPY"]
    return {
        "since": dates[0].isoformat(),
        "through": ends[-1] if ends else None,
        "periods": len(ends),
        "total": {**{g: total(r) for g, r in groups.items()}, **{t: total(r) for t, r in bench.items()}},
        "stats": {**{g: performance(r, spy) for g, r in groups.items()}} if len(ends) >= 12 else {},
    }


def cache_path():
    """Where the back-test's downloaded data is kept between runs (next to the database)."""
    from django.conf import settings
    from pathlib import Path

    return str(Path(settings.DATABASES["default"]["NAME"]).parent / "backtest_data.pickle")


def update_track_record(backtest=True):
    """Snapshot, live record and (optionally) the back-test, saved for the page."""
    take_snapshot()
    saved = SiteFact.get("track_record", {}) or {}
    saved["live"] = live_record()
    if backtest:
        universe = {
            name: (sector, industry)
            for name, sector, industry in StockSummary.objects.values_list("name", "sector", "industry")
        }
        saved["backtest"] = run_backtest(universe, cache=cache_path())
    saved["updated"] = date.today().isoformat()
    SiteFact.put("track_record", saved)
    return saved
