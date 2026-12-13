"""Past earnings for each stock: analysts' EPS estimate vs the EPS reported, from
Yahoo Finance, for the beat/miss chart on the stock page."""

import logging
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import requests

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


NASDAQ = "https://api.nasdaq.com/api/analyst/{ticker}/earnings-date"
NASDAQ_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept": "application/json",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def nasdaq_next(ticker, on=None):
    """The next earnings date Nasdaq lists (often Zacks' estimate from past report dates),
    as {"date", "estimate": None, "source": "nasdaq"}, or None."""
    from datetime import datetime

    response = requests.get(NASDAQ.format(ticker=ticker.replace("-", ".")), headers=NASDAQ_HEADERS, timeout=20)
    response.raise_for_status()
    data = (response.json() or {}).get("data") or {}
    match = re.search(r"([A-Z][a-z]{2}) (\d{1,2}), (\d{4})", data.get("announcement") or "")
    if not match:
        return None
    day = datetime.strptime(" ".join(match.groups()), "%b %d %Y").date()
    if day < (on or date.today()):
        return None
    return {"date": day.isoformat(), "estimate": None, "source": "nasdaq"}


def _with_nasdaq(name, earnings):
    """Add Nasdaq's next date when Yahoo has none."""
    if earnings and earnings.get("next"):
        return earnings
    try:
        upcoming = nasdaq_next(name)
    except Exception as error:  # noqa: BLE001
        log.debug("Nasdaq earnings date failed for %s: %s", name, error)
        return earnings
    if not upcoming:
        return earnings
    return {**(earnings or {"history": []}), "next": upcoming}


def fill_missing_next(on=None):
    """For stocks with no upcoming earnings date from finviz or Yahoo, ask Nasdaq."""
    from .market import report_date
    from .market import today as market_today

    on = on or market_today()
    saved = dict(CompanyReport.objects.values_list("name", "earnings"))
    todo = []
    for name, facts in StockInfo.objects.exclude(mkt_cap__isnull=True).values_list("name", "key_facts"):
        found = report_date(facts, saved.get(name), on)
        if not (found and found[2]):
            todo.append(name)
    log.info("Earnings: %d stocks without a next date; asking Nasdaq", len(todo))
    added = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for name, earnings in pool.map(lambda n: (n, _with_nasdaq(n, saved.get(n) or None)), todo):
            if earnings and earnings.get("next"):
                CompanyReport.objects.get_or_create(name=name)
                CompanyReport.objects.filter(name=name).update(earnings=earnings)
                added += 1
    log.info("Earnings: Nasdaq gave a next date for %d of %d", added, len(todo))
    return {"added": added, "asked": len(todo)}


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
            earnings = fetch_earnings(name)
        except Exception as error:  # one bad ticker shouldn't stop the rest
            log.debug("Earnings failed for %s: %s", name, error)
            earnings = None
        return name, _with_nasdaq(name, earnings)

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for number, (name, earnings) in enumerate(pool.map(fetch, tickers), 1):
            if earnings and (earnings.get("history") or earnings.get("next")):
                report, _ = CompanyReport.objects.get_or_create(name=name)
                if not earnings.get("history"):
                    # Only a date (Yahoo failed or has nothing): keep the saved quarters.
                    earnings = {**(report.earnings or {}), "next": earnings["next"]}
                CompanyReport.objects.filter(name=name).update(earnings=earnings)
                saved += 1
            else:
                failed += 1
            if number % 250 == 0:
                log.info("Earnings: %d/%d stocks done", number, len(tickers))
    log.info("Earnings: saved %d, none for %d", saved, failed)
    return {"saved": saved, "missing": failed}
