"""Past earnings for each stock: analysts' EPS estimate vs the EPS reported, from
Yahoo Finance, for the beat/miss chart on the stock page."""

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from myapp.models import CompanyReport, StockInfo

log = logging.getLogger(__name__)

QUARTERS = 8  # reported quarters kept for the chart
WORKERS = 4


def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) else round(number, 4)


def fetch_earnings(ticker):
    """{"history": [{"date", "estimate", "actual", "surprise"}, ...] oldest first,
    "next": {"date", "estimate"} or None} from Yahoo, or None if it has nothing."""
    import yfinance as yf  # slow import; only needed here

    frame = yf.Ticker(ticker).get_earnings_dates(limit=16)
    if frame is None or frame.empty:
        return None
    history, upcoming = [], []
    for when, row in frame.iterrows():
        day = when.date().isoformat()
        estimate, actual = _number(row.get("EPS Estimate")), _number(row.get("Reported EPS"))
        if actual is None:
            if when.date() >= date.today():
                upcoming.append({"date": day, "estimate": estimate})
            continue
        surprise = _number(row.get("Surprise(%)"))
        history.append({"date": day, "estimate": estimate, "actual": actual, "surprise": surprise})
    history.sort(key=lambda item: item["date"])
    upcoming.sort(key=lambda item: item["date"])
    return {"history": history[-QUARTERS:], "next": upcoming[0] if upcoming else None}


def _recent_reporters(days=4):
    """Tickers whose last earnings (finviz's date) were in the past few days."""
    from .market import earnings_date, today

    on = today()
    names = []
    for name, facts in StockInfo.objects.values_list("name", "key_facts"):
        parsed = earnings_date((facts or {}).get("Earnings") if isinstance(facts, dict) else None, on)
        if parsed and on - timedelta(days=days) <= parsed[0] <= on:
            names.append(name)
    return names


def update_earnings(tickers=None, recent=False):
    """Fetch and save the earnings history for the given stocks, every stock, or (recent)
    just the ones that reported in the past few days."""
    if tickers is None:
        tickers = _recent_reporters() if recent else list(StockInfo.objects.order_by("name").values_list("name", flat=True))
    saved = failed = 0

    def fetch(name):
        try:
            return name, fetch_earnings(name)
        except Exception as error:  # one bad ticker shouldn't stop the rest
            log.debug("Earnings failed for %s: %s", name, error)
            return name, None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for number, (name, earnings) in enumerate(pool.map(fetch, tickers), 1):
            if earnings and earnings["history"]:
                CompanyReport.objects.get_or_create(name=name)
                CompanyReport.objects.filter(name=name).update(earnings=earnings)
                saved += 1
            else:
                failed += 1
            if number % 250 == 0:
                log.info("Earnings: %d/%d stocks done", number, len(tickers))
    log.info("Earnings: saved %d, none for %d", saved, failed)
    return {"saved": saved, "missing": failed}
