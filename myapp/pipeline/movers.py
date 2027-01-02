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


# The candle chart for each period: (Yahoo period, bar size). As of the last close.
CANDLES = {"day": ("1d", "15m"), "week": ("5d", "1h"), "month": ("1mo", "1d")}
CANDLE_PICKS = 60  # per side and period, a few more than the page shows


def candle_tickers(rows, caps):
    """The stocks that can show on the page: the biggest gainers and losers for each
    period, by percent and by market value."""
    picks = set()
    for period in PERIODS:
        for unit in ("pct", "usd"):
            def change(row):
                pct = row.get(f"{period}_pct")
                if pct is None or (unit == "usd" and not caps.get(row["name"])):
                    return None
                return pct if unit == "pct" else caps[row["name"]] * (1 - 1 / (1 + pct / 100))
            ranked = sorted((r for r in rows if change(r) is not None), key=change)
            picks.update(r["name"] for r in ranked[:CANDLE_PICKS] + ranked[-CANDLE_PICKS:])
    return picks


def update_mover_candles(rows):
    from .prices import candle_bars

    caps = dict(StockSummary.objects.filter(mkt_cap__isnull=False).values_list("name", "mkt_cap"))
    tickers = sorted(candle_tickers(rows, caps))
    bars = {period: candle_bars(tickers, yahoo_period, interval) for period, (yahoo_period, interval) in CANDLES.items()}
    SiteFact.put("mover_bars", bars)
    log.info("Mover candles: %s", {p: len(b) for p, b in bars.items()})


def update_movers(candles=True):
    """Recompute the movers for every rated stock and save them."""
    rated = set(StockSummary.objects.filter(overall_rank__isnull=False).values_list("name", flat=True))
    rows = []
    for name, prices in StockInfo.objects.filter(name__in=rated).values_list("name", "prices").iterator(chunk_size=200):
        row = mover_row(name, _closes(prices))
        if row:
            rows.append(row)
    SiteFact.put("movers", {"rows": rows})
    log.info("Movers: %d stocks", len(rows))
    if candles:
        try:
            update_mover_candles(rows)
        except Exception as error:
            log.warning("Mover candles failed: %s", error)
    return len(rows)
