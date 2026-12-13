"""Accumulation: whether big money has been buying or selling a stock lately, from
daily prices and volume (the idea behind IBD's Accumulation/Distribution rating).

Funds can't build or sell a large position quietly, so their trading shows up as
heavy volume. The up/down volume ratio adds up the shares traded on days the stock
rose and divides by the shares traded on days it fell, over the last 13 weeks
(65 trading days). Above 1 means more volume on up days (buying); below 1 more on
down days (selling). Ratios are graded on the same curve as everything else
(A+ to F-), against every stock.
"""

from .grading import letter_grade, percentile_ranks

SESSIONS = 65  # about 13 weeks of trading days
MIN_SESSIONS = 40


def up_down_volume(closes, volumes):
    """Volume on up days / volume on down days over the last SESSIONS days, or None
    without enough data. `closes` and `volumes` are daily, oldest first, same length."""
    pairs = [(c, v) for c, v in zip(closes, volumes) if c is not None and v is not None]
    pairs = pairs[-(SESSIONS + 1) :]
    if len(pairs) < MIN_SESSIONS + 1:
        return None
    up = down = 0.0
    for (previous, _), (close, volume) in zip(pairs, pairs[1:]):
        if close > previous:
            up += volume
        elif close < previous:
            down += volume
    if down <= 0 or up <= 0:
        return None
    return round(up / down, 3)


def accumulation_grades(ratios):
    """{ticker: letter grade} from {ticker: up/down volume ratio} (None -> "N/A")."""
    known = {name: ratio for name, ratio in ratios.items() if ratio is not None}
    ranks = percentile_ranks(known) if known else {}
    return {name: letter_grade(ranks.get(name)) for name in ratios}


def refresh_summary_grades():
    """Regrade the list table's accumulation from StockInfo's ratios (after a price update)."""
    from django.db import transaction

    from .models import StockInfo, StockSummary

    ratios = dict(StockInfo.objects.values_list("name", "up_down_volume"))
    grades = accumulation_grades(ratios)
    rows = list(StockSummary.objects.only("name"))
    for row in rows:
        row.up_down_volume = ratios.get(row.name)
        row.accumulation_grade = grades.get(row.name, "N/A")
    with transaction.atomic():
        StockSummary.objects.bulk_update(rows, ["up_down_volume", "accumulation_grade"], batch_size=500)
    return len(rows)


def institutional_flow(mkt_cap, inst_own, inst_trans):
    """Estimated dollars institutions added (negative: sold) over the last quarter.

    inst_own: percent of the shares institutions hold now; inst_trans: percent change
    in their shares over 3 months. Their holding is worth mkt_cap * inst_own; it grew
    by inst_trans percent, so they added holding * t / (100 + t), at today's price.
    """
    if mkt_cap is None or inst_own is None or inst_trans is None or inst_trans <= -100:
        return None
    holding = mkt_cap * inst_own / 100
    return holding * inst_trans / (100 + inst_trans)
