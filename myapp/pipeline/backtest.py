"""The track record: how stocks with each grade did afterwards, month by month.

Back-test
---------
For every month since START, each stock is graded with the site's own grader
(myapp.grading) using only what was public at the end of that month:

* Fundamentals from the SEC's XBRL "frames" (every company's reported value for one
  item and quarter). A quarter counts as public 45 days after it ends (75 days for
  the fourth quarter, which comes with the annual report): the filing deadlines.
* Prices from Yahoo (monthly). Market value = price x shares outstanding, with the
  shares adjusted for later stock splits so they match Yahoo's split-adjusted prices.

The metrics are the ones the site grades that can be rebuilt from filings: revenue,
revenue growth, earnings, profit margin, EPS, P/E, P/S and P/B. Analysts' forecasts
(forward P/E, PEG, forward EPS growth), EBITDA growth and the AI grade are left out:
there's no free record of past forecasts, and the AI knows what happened next.

Then each month's grades are compared with the next month's total return (with
dividends): equal-weighted portfolios by grade, against the S&P 500 (SPY), the
Nasdaq-100 (QQQ) and the Russell 2000 (IWM), plus regressions of return on score.

Known bias: the stock list is today's, so companies that went bust or were bought
are missing (survivorship bias), which flatters every grade a little.

Live record
-----------
Every Saturday the real grades are saved (GradeSnapshot); the live record compares
each grade group's return to the indexes from one snapshot to the next.
"""

from __future__ import annotations

import logging
import math
import time
from collections import defaultdict
from datetime import date, timedelta

import requests

from myapp.grading import GRADE_MIDPOINTS, NO_GRADE, StockData, grade_stocks

log = logging.getLogger(__name__)

START = date(2013, 1, 31)  # first month graded (needs two years of quarters before it)
FIRST_YEAR = 2010  # first year of filings fetched
MIN_MKT_CAP = 300e6  # smaller companies left out (and not rated live: grading.MIN_RATED_CAP)
MIN_PRICE = 2.0
BENCHMARKS = {"SPY": "S&P 500", "QQQ": "Nasdaq-100", "IWM": "Russell 2000"}
GROUPS = {
    "A": ("A+", "A", "A-"),
    "B": ("B+", "B", "B-"),
    "C": ("C+", "C", "C-"),
    "D": ("D+", "D", "D-"),
    "F": ("F+", "F", "F-"),
}
TOP_N = 50

SEC_FRAME = "https://data.sec.gov/api/xbrl/frames/{taxonomy}/{tag}/{unit}/{period}.json"
SEC_TICKERS = "https://www.sec.gov/files/company_tickers.json"
# The SEC asks automated clients to name themselves.
SEC_HEADERS = {"User-Agent": "Nixreenr research contact@nixreenr.com"}
REVENUE_TAGS = (
    "Revenues",
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
)
QUARTER_LAG = 45  # days after a quarter ends before its 10-Q is out
ANNUAL_LAG = 75  # ... and for the fourth quarter (10-K)


# --- Dates -------------------------------------------------------------------


def month_ends(start, end):
    """Last day of each month from start to end."""
    days, year, month = [], start.year, start.month
    while True:
        last = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
        if last > end:
            return days
        days.append(last)
        year, month = year + month // 12, month % 12 + 1


def quarter_end(year, quarter):
    return date(year + quarter // 4, quarter * 3 % 12 + 1, 1) - timedelta(days=1)


def available_on(year, quarter):
    """When a calendar quarter's numbers are public."""
    return quarter_end(year, quarter) + timedelta(days=ANNUAL_LAG if quarter == 4 else QUARTER_LAG)


def latest_quarter(on):
    """The last (year, quarter) whose numbers are public on `on`."""
    year, quarter = on.year, (on.month - 1) // 3 + 1
    for _ in range(8):
        if available_on(year, quarter) <= on:
            return year, quarter
        year, quarter = (year, quarter - 1) if quarter > 1 else (year - 1, 4)
    return None


def previous(year, quarter, steps=1):
    for _ in range(steps):
        year, quarter = (year, quarter - 1) if quarter > 1 else (year - 1, 4)
    return year, quarter


# --- SEC filings ---------------------------------------------------------------


def _frame(session, taxonomy, tag, unit, period, wanted=None):
    """{cik: value} for one item and period ("CY2019Q2", "CY2019", "CY2019Q4I"),
    only for the CIKs in `wanted` (if given), to keep memory down."""
    url = SEC_FRAME.format(taxonomy=taxonomy, tag=tag, unit=unit, period=period)
    for attempt in range(4):
        try:
            response = session.get(url, headers=SEC_HEADERS, timeout=60)
        except requests.RequestException as error:
            log.warning("SEC frame %s failed: %s", url, error)
            time.sleep(2 + attempt * 5)
            continue
        time.sleep(0.15)  # the SEC allows 10 requests a second
        if response.status_code == 404:
            return {}  # nobody reported this item for this period
        if response.ok:
            rows = response.json().get("data", [])
            return {row["cik"]: float(row["val"]) for row in rows if wanted is None or row["cik"] in wanted}
        time.sleep(2 + attempt * 5)
    return {}


def fetch_fundamentals(last_year, wanted=None):
    """Per company (CIK): quarterly revenue and net income, and equity and shares at
    each quarter end. {"revenue": {(y, q): {cik: v}}, "income": ..., "equity": ..., "shares": ...}"""
    session = requests.Session()
    quarters = [(y, q) for y in range(FIRST_YEAR, last_year + 1) for q in (1, 2, 3, 4)]
    data = {"revenue": defaultdict(dict), "income": defaultdict(dict), "gross": defaultdict(dict),
            "equity": {}, "shares": {}, "assets": {}}
    annual = {"revenue": defaultdict(dict), "income": defaultdict(dict), "gross": defaultdict(dict)}

    def merge(target, values):
        for cik, value in values.items():
            target.setdefault(cik, value)  # the first tag that has a value wins

    for year in range(FIRST_YEAR, last_year + 1):
        for tag in REVENUE_TAGS:
            merge(annual["revenue"][year], _frame(session, "us-gaap", tag, "USD", f"CY{year}", wanted))
        merge(annual["income"][year], _frame(session, "us-gaap", "NetIncomeLoss", "USD", f"CY{year}", wanted))
        merge(annual["gross"][year], _frame(session, "us-gaap", "GrossProfit", "USD", f"CY{year}", wanted))
    for year, quarter in quarters:
        period = f"CY{year}Q{quarter}"
        for tag in REVENUE_TAGS:
            merge(data["revenue"][year, quarter], _frame(session, "us-gaap", tag, "USD", period, wanted))
        merge(data["income"][year, quarter], _frame(session, "us-gaap", "NetIncomeLoss", "USD", period, wanted))
        merge(data["gross"][year, quarter], _frame(session, "us-gaap", "GrossProfit", "USD", period, wanted))
        data["assets"][year, quarter] = _frame(session, "us-gaap", "Assets", "USD", period + "I", wanted)
        data["equity"][year, quarter] = _frame(session, "us-gaap", "StockholdersEquity", "USD", period + "I", wanted)
        data["shares"][year, quarter] = _frame(session, "dei", "EntityCommonStockSharesOutstanding", "shares", period + "I", wanted)
        log.info("Track record: filings for %s loaded", period)

    # Most companies don't report the fourth quarter on its own: it's the year minus
    # the first three quarters.
    for key in ("revenue", "income", "gross"):
        for year in range(FIRST_YEAR, last_year + 1):
            q4 = data[key][year, 4]
            for cik, total in annual[key][year].items():
                if cik in q4:
                    continue
                parts = [data[key][year, q].get(cik) for q in (1, 2, 3)]
                if None not in parts:
                    q4[cik] = total - sum(parts)
    return data


def trailing(series, cik, year, quarter):
    """Sum of the four quarters ending with (year, quarter), or None if one is missing."""
    total = 0.0
    for step in range(4):
        value = series.get(previous(year, quarter, step), {}).get(cik)
        if value is None:
            return None
        total += value
    return total


def sec_ciks(session=None):
    """{ticker: cik} from the SEC's ticker list."""
    response = (session or requests).get(SEC_TICKERS, headers=SEC_HEADERS, timeout=60)
    response.raise_for_status()
    return {row["ticker"].upper(): row["cik_str"] for row in response.json().values()}


# --- Prices --------------------------------------------------------------------


def fetch_prices(tickers, start):
    """{ticker: {"close": {month_end: split-adjusted close}, "total": {month_end: close
    with dividends}, "splits": {month_end: ratio}}} from Yahoo, monthly."""
    import pandas as pd  # noqa: F401  (yfinance needs it)
    import yfinance as yf

    prices = {}
    tickers = sorted(set(tickers))
    for chunk_start in range(0, len(tickers), 200):
        chunk = tickers[chunk_start : chunk_start + 200]
        try:
            frame = yf.download(
                chunk, start=start.isoformat(), interval="1mo", auto_adjust=False, actions=True,
                progress=False, group_by="ticker", threads=True,
            )
        except Exception as error:  # noqa: BLE001
            log.warning("Track record: prices failed for a batch: %s", error)
            continue
        for ticker in chunk:
            try:
                rows = frame[ticker] if len(chunk) > 1 else frame
            except KeyError:
                continue
            close, total, splits = {}, {}, {}
            for when, row in rows.iterrows():
                month = month_ends(when.date(), when.date() + timedelta(days=31))[0]
                c, t, s = row.get("Close"), row.get("Adj Close"), row.get("Stock Splits")
                if c is not None and not math.isnan(c) and t is not None and not math.isnan(t):
                    close[month], total[month] = float(c), float(t)
                if s is not None and not math.isnan(s) and s > 0:
                    splits[month] = float(s)
            if close:
                prices[ticker] = {"close": close, "total": total, "splits": splits}
        log.info("Track record: prices %d/%d", min(chunk_start + 200, len(tickers)), len(tickers))
    return prices


def split_factor_after(splits, month):
    """How many of today's shares one share at `month` became (splits after it)."""
    factor = 1.0
    for when, ratio in splits.items():
        if when > month:
            factor *= ratio
    return factor


# --- Grading each month ------------------------------------------------------------


def month_inputs(month, universe, ciks, fundamentals, prices):
    """StockData for each stock that can be graded at the end of `month`, and its
    market value."""
    found = latest_quarter(month)
    if not found:
        return [], {}
    year, quarter = found
    year_ago = previous(year, quarter, 4)
    shares_month = month_ends(quarter_end(year, quarter), quarter_end(year, quarter))[0]
    stocks, caps = [], {}
    for ticker, (sector, industry) in universe.items():
        cik, price = ciks.get(ticker), prices.get(ticker)
        if cik is None or price is None or month not in price["close"]:
            continue
        close = price["close"][month]
        shares = fundamentals["shares"].get((year, quarter), {}).get(cik) or fundamentals["shares"].get(
            previous(year, quarter), {}
        ).get(cik)
        if not shares or close < MIN_PRICE:
            continue
        shares *= split_factor_after(price["splits"], shares_month)
        cap = close * shares
        if cap < MIN_MKT_CAP:
            continue
        revenue = trailing(fundamentals["revenue"], cik, year, quarter)
        income = trailing(fundamentals["income"], cik, year, quarter)
        revenue_before = trailing(fundamentals["revenue"], cik, *year_ago)
        equity = fundamentals["equity"].get((year, quarter), {}).get(cik)
        values = {
            "revenue": revenue,
            "rev_growth": (revenue / revenue_before - 1) * 100 if revenue and revenue_before and revenue_before > 0 else None,
            "profit": income,
            "profit_margin": income / revenue * 100 if income is not None and revenue and revenue > 0 else None,
            "eps": income / shares if income is not None else None,
            "pe": cap / income if income and income > 0 else None,
            "ps": cap / revenue if revenue and revenue > 0 else None,
            "pb": cap / equity if equity and equity > 0 else None,
        }
        values.update(extra_factors(month, price, fundamentals, cik, year, quarter, cap, shares, income, equity, revenue))
        stocks.append(StockData(name=ticker, industry=industry, sector=sector, values=values))
        caps[ticker] = cap
    return stocks, caps


def months_back(month, count):
    """The month end `count` months before `month`."""
    year, number = month.year, month.month - count
    while number <= 0:
        year, number = year - 1, number + 12
    return month_ends(date(year, number, 1), date(year, number, 28) + timedelta(days=4))[0]


def extra_factors(month, price, fundamentals, cik, year, quarter, cap, shares, income, equity, revenue):
    """Measures for testing other grading formulas (pipeline/grade_experiments.py)."""
    total = price["total"]
    values = {"mkt_cap": cap}
    # Momentum: the past year's return, leaving out the latest month (short-term moves
    # tend to reverse).
    start, skip = total.get(months_back(month, 12)), total.get(months_back(month, 1))
    if start and skip:
        values["momentum"] = skip / start - 1
    # Volatility: how much the monthly return swung over the past year.
    returns = []
    for back in range(12):
        later, earlier = total.get(months_back(month, back)), total.get(months_back(month, back + 1))
        if later and earlier:
            returns.append(later / earlier - 1)
    if len(returns) >= 10:
        values["volatility"] = stdev(returns)
    assets = fundamentals.get("assets", {}).get((year, quarter), {}).get(cik)
    year_ago = previous(year, quarter, 4)
    assets_before = fundamentals.get("assets", {}).get(year_ago, {}).get(cik)
    gross = trailing(fundamentals.get("gross", {}), cik, year, quarter)
    if gross is not None and assets and assets > 0:
        values["gross_profitability"] = gross / assets
    if income is not None and equity and equity > 0:
        values["roe"] = income / equity
    if income is not None and assets and assets > 0:
        values["roa"] = income / assets
    if assets and assets_before and assets_before > 0:
        values["asset_growth"] = assets / assets_before - 1
    shares_before = fundamentals["shares"].get(year_ago, {}).get(cik)
    if shares_before:
        before_month = month_ends(quarter_end(*year_ago), quarter_end(*year_ago))[0]
        shares_before *= split_factor_after(price["splits"], before_month)
        values["share_change"] = shares / shares_before - 1
    if income is not None:
        values["earnings_yield"] = income / cap
    if equity is not None:
        values["book_yield"] = equity / cap
    if revenue:
        values["sales_yield"] = revenue / cap
    return values


def next_month(month):
    return month_ends(month + timedelta(days=1), month + timedelta(days=40))[0]


def forward_return(price, month):
    later = next_month(month)
    if price is None or month not in price["total"] or later not in price["total"]:
        return None
    start, end = price["total"][month], price["total"][later]
    return end / start - 1 if start > 0 else None


def grade_history(universe, ciks, fundamentals, prices, months, weights=None):
    """Per month: [(ticker, overall score, overall grade, performance grade, valuation
    grade, next month's return)]."""
    history = {}
    for month in months:
        stocks, _ = month_inputs(month, universe, ciks, fundamentals, prices)
        if len(stocks) < 100:
            continue
        results = grade_stocks(stocks, weights)
        rows = []
        for ticker, result in results.items():
            if result.overall_score is None:
                continue
            rows.append(
                (
                    ticker,
                    result.overall_score,
                    result.overall_grade,
                    result.category_grades.get("performance", NO_GRADE),
                    result.category_grades.get("valuation", NO_GRADE),
                    forward_return(prices.get(ticker), month),
                )
            )
        history[month] = rows
        log.info("Track record: %s graded (%d stocks)", month, len(rows))
    return history


# --- Statistics ------------------------------------------------------------------


def mean(values):
    return sum(values) / len(values) if values else None


def stdev(values):
    if len(values) < 2:
        return None
    average = mean(values)
    return math.sqrt(sum((v - average) ** 2 for v in values) / (len(values) - 1))


def p_value(t):
    """Two-sided p-value for a t-statistic (normal approximation; fine past ~30 months)."""
    return math.erfc(abs(t) / math.sqrt(2))


def t_test(values):
    """(mean, t-statistic, p-value) for monthly numbers averaging zero."""
    average, spread = mean(values), stdev(values)
    if average is None or not spread:
        return average, None, None
    t = average / (spread / math.sqrt(len(values)))
    return average, t, p_value(t)


def ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    result = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            result[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return result


def correlation(xs, ys):
    mx, my = mean(xs), mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if not sx or not sy:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def slope(xs, ys):
    mx, my = mean(xs), mean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else None


def performance(monthly, benchmark=None):
    """CAGR, volatility, Sharpe (no risk-free rate), worst drop and how often it beat
    the benchmark, from monthly returns."""
    if not monthly:
        return {}
    growth, peak, worst = 1.0, 1.0, 0.0
    for r in monthly:
        growth *= 1 + r
        peak = max(peak, growth)
        worst = min(worst, growth / peak - 1)
    years = len(monthly) / 12
    volatility = (stdev(monthly) or 0) * math.sqrt(12)
    cagr = growth ** (1 / years) - 1 if years > 0 and growth > 0 else None
    stats = {
        "cagr": cagr,
        "total": growth - 1,
        "volatility": volatility,
        "sharpe": (mean(monthly) * 12) / volatility if volatility else None,
        "max_drawdown": worst,
    }
    if benchmark:
        pairs = [(r, b) for r, b in zip(monthly, benchmark) if b is not None]
        stats["beat_months"] = sum(1 for r, b in pairs if r > b) / len(pairs) if pairs else None
    return stats


def regression(history, score_of):
    """Each month: rank correlation (IC) and OLS slope of next month's return on the
    score; then their averages and t-statistics across months (Fama-MacBeth)."""
    ics, slopes, spreads = [], [], []
    for rows in history.values():
        pairs = [(score_of(row), row[5]) for row in rows if row[5] is not None and score_of(row) is not None]
        if len(pairs) < 50:
            continue
        xs, ys = [p[0] / 100 for p in pairs], [p[1] for p in pairs]
        ic = correlation(ranks(xs), ranks(ys))
        b = slope(xs, ys)
        if ic is not None:
            ics.append(ic)
        if b is not None:
            slopes.append(b)
        # By score only: ties keep their (alphabetical) order. Sorting the pairs would
        # break ties by return and put the winners in the top fifth.
        ordered = sorted(pairs, key=lambda pair: pair[0])
        fifth = len(ordered) // 5
        spreads.append(mean([y for _, y in ordered[-fifth:]]) - mean([y for _, y in ordered[:fifth]]))
    ic, ic_t, ic_p = t_test(ics)
    b, b_t, b_p = t_test(slopes)
    spread, spread_t, spread_p = t_test(spreads)
    return {
        "months": len(ics),
        "ic": ic,
        "ic_t": ic_t,
        "ic_p": ic_p,
        "ic_positive": sum(1 for v in ics if v > 0) / len(ics) if ics else None,
        # Extra return a year for a stock scoring 100 vs one scoring 0.
        "slope_annual": b * 12 if b is not None else None,
        "slope_t": b_t,
        "slope_p": b_p,
        # Best fifth minus worst fifth, a year.
        "spread_annual": spread * 12 if spread is not None else None,
        "spread_t": spread_t,
        "spread_p": spread_p,
    }


def summarise(history, benchmark_prices):
    """Everything the Track record page shows."""
    months = sorted(history)
    groups = {name: [] for name in GROUPS}
    groups["top"] = []
    groups["all"] = []
    bench = {ticker: [] for ticker in BENCHMARKS}
    used = []
    yearly = defaultdict(lambda: defaultdict(lambda: 1.0))
    for month in months:
        rows = [row for row in history[month] if row[5] is not None]
        bench_returns = {t: forward_return(benchmark_prices.get(t), month) for t in BENCHMARKS}
        if not rows or any(v is None for v in bench_returns.values()):
            continue
        used.append(next_month(month))
        for name, letters in GROUPS.items():
            returns = [row[5] for row in rows if row[2] in letters]
            groups[name].append(mean(returns) if returns else 0.0)
        best = sorted(rows, key=lambda row: -row[1])[:TOP_N]
        groups["top"].append(mean([row[5] for row in best]))
        groups["all"].append(mean([row[5] for row in rows]))
        for ticker, value in bench_returns.items():
            bench[ticker].append(value)
        year = next_month(month).year
        for name in ("A", "F", "top", "all"):
            yearly[year][name] *= 1 + groups[name][-1]
        for ticker in BENCHMARKS:
            yearly[year][ticker] *= 1 + bench[ticker][-1]

    def curve(returns):
        value, points = 10000.0, []
        for r in returns:
            value *= 1 + r
            points.append(round(value, 2))
        return points

    spy = bench["SPY"]
    return {
        "generated": date.today().isoformat(),
        "start": used[0].isoformat() if used else None,
        "end": used[-1].isoformat() if used else None,
        "months": [m.isoformat() for m in used],
        "curves": {**{name: curve(r) for name, r in groups.items()}, **{t: curve(r) for t, r in bench.items()}},
        "stats": {**{name: performance(r, spy) for name, r in groups.items()}, **{t: performance(r, spy) for t, r in bench.items()}},
        "yearly": {str(y): {k: v - 1 for k, v in row.items()} for y, row in sorted(yearly.items())},
        "regression": {
            "overall": regression(history, lambda row: row[1]),
            "performance": regression(history, lambda row: GRADE_MIDPOINTS.get(row[3])),
            "valuation": regression(history, lambda row: GRADE_MIDPOINTS.get(row[4])),
        },
        "stocks_per_month": round(mean([len(history[m]) for m in months])) if months else 0,
        "settings": {"min_mkt_cap": MIN_MKT_CAP, "top_n": TOP_N},
    }


CACHE_VERSION = 2  # bump when fetch_fundamentals or fetch_prices change what they return


def load_data(universe, end, cache=None, max_age_days=6):
    """(ciks, fundamentals, prices), downloaded or read back from `cache` (a file path)
    if that's under max_age_days old, so formula tests don't refetch everything."""
    import pickle
    from pathlib import Path

    if cache and Path(cache).exists() and time.time() - Path(cache).stat().st_mtime < max_age_days * 86400:
        try:
            with open(cache, "rb") as handle:
                saved = pickle.load(handle)
            if saved.get("version") == CACHE_VERSION:
                log.info("Track record: using saved data from %s", cache)
                return saved["ciks"], saved["fundamentals"], saved["prices"]
        except Exception as error:  # noqa: BLE001
            log.warning("Track record: saved data unreadable (%s); downloading again", error)
    ciks = sec_ciks()
    tickers = [t for t in universe if t in ciks] + list(BENCHMARKS)
    fundamentals = fetch_fundamentals(end.year, wanted={ciks[t] for t in universe if t in ciks})
    fundamentals = {k: dict(v) for k, v in fundamentals.items()}  # plain dicts pickle smaller
    prices = fetch_prices(tickers, date(START.year - 2, 1, 1))
    if cache:
        with open(cache, "wb") as handle:
            pickle.dump({"version": CACHE_VERSION, "ciks": ciks, "fundamentals": fundamentals, "prices": prices}, handle)
    return ciks, fundamentals, prices


def run_backtest(universe, end=None, cache=None):
    """Grade every month since START and summarise. `universe`: {ticker: (sector, industry)}."""
    end = end or date.today()
    ciks, fundamentals, prices = load_data(universe, end, cache)
    months = [m for m in month_ends(START, end) if next_month(m) <= end]
    history = grade_history(universe, ciks, fundamentals, prices, months)
    return summarise(history, {t: prices.get(t) for t in BENCHMARKS})
