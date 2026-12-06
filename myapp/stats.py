"""The extra statistics a stock's page shows under "show more", in Shares and in the
short-squeeze box. They come from finviz's statistics table (StockInfo.key_facts,
fetched in the news step); none of them count toward a grade.

No Django imports, so it can be tested on its own.
"""

import re
from statistics import median

# (label on the page, finviz key, short explanation shown on hover or "")
PERFORMANCE_MORE = (
    ("Gross margin", "Gross Margin", "Share of sales left after the direct cost of making the product."),
    ("Operating margin", "Oper. Margin", "Share of sales left after all running costs, before interest and tax."),
    ("Return on equity", "ROE", "Yearly profit as a share of shareholders' equity."),
    ("Return on assets", "ROA", "Yearly profit as a share of everything the company owns."),
    ("Return on invested capital", "ROIC", "Yearly profit as a share of the money invested in the business."),
    ("Sales growth (quarter)", "Sales Q/Q", "Last quarter's sales vs the same quarter a year before."),
    ("EPS growth (quarter)", "EPS Q/Q", "Last quarter's earnings per share vs the same quarter a year before."),
    ("EPS growth this year (est.)", "EPS this Y", "Analysts' estimate for this fiscal year."),
    ("EPS growth next 5 years (est.)", "EPS next 5Y", "Analysts' estimate, per year."),
    ("Sales growth past 3 / 5 years", "Sales past 3/5Y", "Per year."),
    ("EPS growth past 3 / 5 years", "EPS past 3/5Y", "Per year."),
    ("Current ratio", "Current Ratio", "Short-term assets / bills due within a year. Above 1 is comfortable."),
    ("Quick ratio", "Quick Ratio", "Like the current ratio, without inventory."),
    ("Debt / equity", "Debt/Eq", "Total debt compared with shareholders' equity. Lower is safer."),
    ("Stock return this year", "Perf YTD", ""),
    ("Stock return 1 year", "Perf Year", ""),
    ("Stock return 5 years", "Perf 5Y", ""),
)
VALUATION_MORE = (
    ("Price / free cash flow", "P/FCF", "Share price compared with the cash the business frees up. Lower is cheaper."),
    ("EV / EBITDA", "EV/EBITDA", "Company value including debt, compared with its operating earnings. Lower is cheaper."),
    ("EV / sales", "EV/Sales", "Company value including debt, compared with its sales."),
    ("Price / cash", "P/C", "Share price compared with cash per share."),
    ("Enterprise value", "Enterprise Value", "Market value plus debt, minus cash."),
    ("Book value / share", "Book/sh", ""),
    ("Cash / share", "Cash/sh", ""),
    ("Dividend (yearly, yield)", "Dividend TTM", "Dividends paid over the past year, and that as a share of the price."),
    ("Payout ratio", "Payout", "Share of earnings paid out as dividends."),
    ("Analyst recommendation", "Recom", "Average analyst rating: 1 = strong buy, 3 = hold, 5 = strong sell."),
    ("52-week high", "52W High", "Highest price in the past year, and how far below it the stock is now."),
    ("52-week low", "52W Low", "Lowest price in the past year, and how far above it the stock is now."),
)
SHARES_ROWS = (
    ("Shares outstanding", "Shs Outstand", ""),
    ("Float", "Shs Float", "Shares available to trade (not held by insiders)."),
    ("Insider ownership", "Insider Own", ""),
    ("Insider buying/selling (6 months)", "Insider Trans", "Change in insiders' holdings over the past 6 months."),
    ("Institutional ownership", "Inst Own", ""),
    ("Institutional buying/selling (3 months)", "Inst Trans", ""),
    ("Average volume", "Avg Volume", "Shares traded on an average day (3 months)."),
    ("Relative volume", "Rel Volume", "Today's volume compared with the average."),
    ("Volatility (week / month)", "Volatility W", ""),
    ("RSI (14 days)", "RSI (14)", "Momentum from 0 to 100: above 70 often means overbought, below 30 oversold."),
    ("Options / short selling", "Option/Short", "Whether options trade on it and whether it can be sold short."),
)

# Statistics with no meaningful median across companies (prices, sizes, pairs of numbers).
NO_MEDIAN = {
    "Enterprise Value", "Book/sh", "Cash/sh", "Dividend TTM", "52W High", "52W Low", "Sales past 3/5Y",
    "EPS past 3/5Y", "Shs Outstand", "Shs Float", "Avg Volume", "Option/Short", "Volatility W", "Short Interest",
    "Target Price",
}
MEDIAN_FACTS = tuple(
    key for _, key, _ in PERFORMANCE_MORE + VALUATION_MORE + SHARES_ROWS if key not in NO_MEDIAN
) + ("Short Float", "Short Ratio")

MIN_PEERS = 10

_NUMBER = re.compile(r"^-?\d+(?:\.\d+)?%?$")


def fact_number(text):
    """'48.79%' -> 48.79, '1.02' -> 1.02; anything else (blank, '-', '1.2 3.4%') -> None."""
    text = str(text or "").replace(",", "").strip()
    if not _NUMBER.match(text):
        return None
    return float(text.rstrip("%"))


def group_medians(stocks):
    """stocks: [(industry, sector, key_facts dict)] ->
    {"industry:<name>" or "sector:<name>": ({fact: median}, {fact: count})}."""
    values = {}
    for industry, sector, facts in stocks:
        if not isinstance(facts, dict):
            continue
        for key in MEDIAN_FACTS:
            number = fact_number(facts.get(key))
            if number is None:
                continue
            for group in (f"industry:{industry}", f"sector:{sector}"):
                values.setdefault(group, {}).setdefault(key, []).append(number)
    return {
        group: ({key: round(median(numbers), 2) for key, numbers in by_key.items()}, {k: len(v) for k, v in by_key.items()})
        for group, by_key in values.items()
    }


def fact_median(key, industry_stats, sector_stats):
    """(median, "industry" or "sector") for one statistic, or (None, "") when too few peers report it."""
    for level, stats in (("industry", industry_stats), ("sector", sector_stats)):
        if stats and stats.counts.get(key, 0) >= MIN_PEERS and key in stats.medians:
            return stats.medians[key], level
    return None, ""


def format_median(key, number, example):
    """A median in the same style as the stock's own value ('12.3%' if that has a %)."""
    if number is None:
        return "N/A"
    return f"{number:.2f}%" if str(example or "").strip().endswith("%") or key.endswith(("Margin", "Q/Q")) else f"{number:.2f}"


def fact_rows(definitions, facts, industry_stats=None, sector_stats=None):
    """Rows for one "show more" table: [{"label", "help", "value", "median", "level"}]."""
    facts = facts if isinstance(facts, dict) else {}
    rows = []
    for label, key, help_text in definitions:
        value = facts.get(key)
        if key == "Volatility W" and facts.get("Volatility M"):
            value = f"{facts.get(key, '-')} / {facts['Volatility M']}"
        if not value:
            continue
        number, level = (None, "") if key in NO_MEDIAN else fact_median(key, industry_stats, sector_stats)
        rows.append(
            {
                "label": label,
                "help": help_text,
                "value": value,
                "median": "" if key in NO_MEDIAN else format_median(key, number, value),
                "level": level,
            }
        )
    return rows
