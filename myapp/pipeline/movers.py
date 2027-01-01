"""The Biggest Movers list: each rated stock's change over the last day, week and
month, in percent and dollars, plus its last week of closes for the mini chart.

Worked out once after prices update (reading every price history takes a while)
and saved as SiteFact "movers"; the page just sorts the saved rows.
"""

import json
import logging
import math

from myapp.models import SiteFact, StockInfo, StockSummary

log = logging.getLogger(__name__)

# Trading days back for each period.
PERIODS = {"day": 1, "week": 5, "month": 21}
SPARK_DAYS = 6  # a week of closes: five daily moves


def _closes(prices):
    if isinstance(prices, str):
        try:
            prices = json.loads(prices)
        except ValueError:
            return []
    if not isinstance(prices, list):
        return []
    return [p for p in prices if isinstance(p, (int, float)) and not math.isnan(p) and p > 0]


def mover_row(name, closes):
    """{"name", "close", "spark", "day_pct", "day_usd", ...}, or None without enough prices."""
    if len(closes) < 2:
        return None
    last = closes[-1]
    row = {"name": name, "close": round(last, 2), "spark": [round(p, 2) for p in closes[-SPARK_DAYS:]]}
    for period, days in PERIODS.items():
        if len(closes) > days:
            before = closes[-1 - days]
            row[f"{period}_pct"] = round((last / before - 1) * 100, 2)
            row[f"{period}_usd"] = round(last - before, 2)
    return row


def update_movers():
    """Recompute the movers for every rated stock and save them."""
    rated = set(StockSummary.objects.filter(overall_rank__isnull=False).values_list("name", flat=True))
    rows = []
    for name, prices in StockInfo.objects.filter(name__in=rated).values_list("name", "prices").iterator(chunk_size=200):
        row = mover_row(name, _closes(prices))
        if row:
            rows.append(row)
    SiteFact.put("movers", {"rows": rows})
    log.info("Movers: %d stocks", len(rows))
    return len(rows)
