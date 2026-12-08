"""The longer reading on each stock's page, refreshed weekly:

* financial statements (income, balance sheet, cash flow) for the last few years,
  and the largest funds and institutions holding the stock, from Yahoo Finance;
* the latest annual or quarterly report filed with the SEC (10-K, 10-Q or 20-F):
  a link, and an excerpt of management's discussion of the results;
* the AI's takeaways from the statements and the filing (only redone when either changes,
  so a normal week costs a few hundred requests, not one per stock).

Insider trades come from the finviz quote page, in the news step (pipeline/news.py).
"""

import hashlib
import html
import json
import logging
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

from django.conf import settings
from django.db.models import F

from myapp.models import CompanyReport, StockInfo

from .ai_analysis import _out_of_credits
from .formatting import display_timestamp

log = logging.getLogger(__name__)

REFRESH_DAYS = 6  # a report fetched more recently than this is left alone
FETCH_WORKERS = 3  # stocks fetched at a time
AI_WORKERS = 8  # requests to OpenAI at a time
CHUNK = 60  # stocks fetched, saved and written up together

# SEC asks automated clients to identify themselves and stay under 10 requests a second.
SEC_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; stock-research-bot)", "Accept-Encoding": "gzip, deflate"}
SEC_MAX_PER_SECOND = 5
SEC_FORMS = ("10-K", "10-Q", "20-F")
MAX_FILING_BYTES = 40_000_000
EXCERPT_CHARS = 4500  # the start of management's discussion
LIQUIDITY_CHARS = 2000  # the start of its "liquidity and capital resources" part

# Bump when the AI prompt below changes: every report's takeaways are then rewritten.
COMMENTARY_VERSION = 1

# (label on the page, Yahoo row names to try in order, kind). kind: "money", "eps" or "shares".
INCOME_ROWS = (
    ("Revenue", ("Total Revenue", "Operating Revenue"), "money"),
    ("Gross profit", ("Gross Profit",), "money"),
    ("Operating income", ("Operating Income", "Total Operating Income As Reported"), "money"),
    ("EBITDA", ("EBITDA", "Normalized EBITDA"), "money"),
    ("Net income", ("Net Income", "Net Income Common Stockholders"), "money"),
    ("EPS (diluted)", ("Diluted EPS",), "eps"),
)
BALANCE_ROWS = (
    ("Cash & investments", ("Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"), "money"),
    ("Current assets", ("Current Assets",), "money"),
    ("Total assets", ("Total Assets",), "money"),
    ("Current liabilities", ("Current Liabilities",), "money"),
    ("Total liabilities", ("Total Liabilities Net Minority Interest",), "money"),
    ("Total debt", ("Total Debt",), "money"),
    ("Net debt", ("Net Debt",), "money"),
    ("Shareholders' equity", ("Stockholders Equity", "Common Stock Equity"), "money"),
    ("Shares outstanding", ("Ordinary Shares Number", "Share Issued"), "shares"),
)
CASH_ROWS = (
    ("Operating cash flow", ("Operating Cash Flow", "Cash Flow From Continuing Operating Activities"), "money"),
    ("Capital spending", ("Capital Expenditure",), "money"),
    ("Free cash flow", ("Free Cash Flow",), "money"),
    ("Stock buybacks", ("Repurchase Of Capital Stock", "Common Stock Payments"), "money"),
    ("Dividends paid", ("Cash Dividends Paid", "Common Stock Dividend Paid"), "money"),
    ("Debt issued (repaid)", ("Net Issuance Payments Of Debt",), "money"),
    ("Stock-based pay", ("Stock Based Compensation",), "money"),
)
STATEMENTS = (("income", INCOME_ROWS), ("balance", BALANCE_ROWS), ("cash", CASH_ROWS))
YEARS = 4


# --- Financial statements ----------------------------------------------------------


def _clean_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(number) or math.isinf(number) else number


def statement_table(frame, rows, years=YEARS):
    """A Yahoo statement (rows = items, columns = fiscal-year ends, newest first) ->
    {"periods": [...oldest first], "rows": [{"label", "kind", "values"}]}.

    Years where none of our rows has a number are dropped (Yahoo often adds an empty one).
    """
    if frame is None or getattr(frame, "empty", True):
        return {"periods": [], "rows": []}
    columns = sorted(frame.columns, key=lambda c: str(c))[-years - 1 :]
    picked = []
    for label, names, kind in rows:
        name = next((n for n in names if n in frame.index), None)
        if name is None:
            continue
        values = [_clean_number(frame.at[name, column]) for column in columns]
        picked.append((label, kind, values))
    keep = [i for i in range(len(columns)) if any(values[i] is not None for _, _, values in picked)][-years:]
    periods = [_period_label(columns[i]) for i in keep]
    table_rows = [
        {"label": label, "kind": kind, "values": [values[i] for i in keep]}
        for label, kind, values in picked
        if any(values[i] is not None for i in keep)
    ]
    return {"periods": periods, "period_ends": [str(columns[i])[:10] for i in keep], "rows": table_rows}


def _period_label(column):
    """A fiscal-year-end column -> 'Sep 2026'."""
    try:
        day = date.fromisoformat(str(column)[:10])
    except ValueError:
        return str(column)[:10]
    return f"{day:%b %Y}"


def fetch_yahoo_parts(ticker):
    """Statements and holders from Yahoo: ({"income", "balance", "cash"}, holders)."""
    import yfinance as yf  # slow import; only needed here

    stock = yf.Ticker(ticker)
    financials = {}
    attributes = {"income": "income_stmt", "balance": "balance_sheet", "cash": "cashflow"}
    for key, rows in STATEMENTS:
        try:
            financials[key] = statement_table(getattr(stock, attributes[key]), rows)
        except Exception as error:  # one missing statement shouldn't lose the others
            log.debug("Yahoo %s statement failed for %s: %s", key, ticker, error)
            financials[key] = {"periods": [], "rows": []}
    holders = {}
    try:
        holders["institutions"] = holder_rows(stock.institutional_holders)
        holders["funds"] = holder_rows(stock.mutualfund_holders)
        holders["breakdown"] = holder_breakdown(stock.major_holders)
    except Exception as error:
        log.debug("Yahoo holders failed for %s: %s", ticker, error)
    return financials, holders


def holder_rows(frame):
    """Yahoo's top-holders table -> [{"holder", "date", "shares", "value", "pct_held", "pct_change"}]."""
    if frame is None or getattr(frame, "empty", True):
        return []
    rows = []
    for row in frame.to_dict("records"):
        name = str(row.get("Holder") or "").strip()
        if not name:
            continue
        reported = row.get("Date Reported")
        shares = _clean_number(row.get("Shares"))
        rows.append(
            {
                "holder": name,
                "date": reported.strftime("%Y-%m-%d") if hasattr(reported, "strftime") else str(reported or "")[:10],
                "shares": int(shares) if shares is not None else None,
                "value": _clean_number(row.get("Value")),
                "pct_held": _clean_number(row.get("pctHeld")),
                "pct_change": _clean_number(row.get("pctChange")),
            }
        )
    return rows


def holder_breakdown(frame):
    """Yahoo's major-holders summary -> {"insiders": 0.017, "institutions": 0.665, "institution_count": 7792}."""
    if frame is None or getattr(frame, "empty", True):
        return {}
    names = {
        "insidersPercentHeld": "insiders",
        "institutionsPercentHeld": "institutions",
        "institutionsFloatPercentHeld": "institutions_float",
        "institutionsCount": "institution_count",
    }
    column = frame.columns[0]
    found = {}
    for key, label in names.items():
        if key in frame.index:
            value = _clean_number(frame.at[key, column])
            if value is not None:
                found[label] = value
    return found


# --- SEC filings -----------------------------------------------------------------


class _RateLimit:
    """At most `per_second` calls a second, across threads."""

    def __init__(self, per_second):
        self.interval = 1.0 / per_second
        self.lock = threading.Lock()
        self.next_time = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            pause = self.next_time - now
            self.next_time = max(now, self.next_time) + self.interval
        if pause > 0:
            time.sleep(pause)


_sec_limit = _RateLimit(SEC_MAX_PER_SECOND)


def sec_get(url, max_bytes=MAX_FILING_BYTES):
    import gzip
    import urllib.request
    import zlib

    _sec_limit.wait()
    request = urllib.request.Request(url, headers=SEC_HEADERS)
    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read(max_bytes + 1)
        encoding = response.headers.get("Content-Encoding", "")
    if len(body) > max_bytes:
        raise ValueError(f"{url} is larger than {max_bytes} bytes")
    if encoding == "gzip":
        body = gzip.decompress(body)
    elif encoding == "deflate":
        body = zlib.decompress(body)
    return body


def sec_ticker_map():
    """{ticker: CIK number} for every company filing with the SEC (one request)."""
    data = json.loads(sec_get("https://www.sec.gov/files/company_tickers.json"))
    return {normalize_ticker(row["ticker"]): int(row["cik_str"]) for row in data.values()}


def normalize_ticker(ticker):
    return str(ticker).upper().replace(".", "-")


def latest_filing(cik):
    """The newest 10-K, 10-Q or 20-F: {"form", "date", "period", "accession", "url", "index_url"} or {}."""
    data = json.loads(sec_get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json"))
    recent = data.get("filings", {}).get("recent", {})
    for form, filed, period, accession, document in zip(
        recent.get("form", []),
        recent.get("filingDate", []),
        recent.get("reportDate", []),
        recent.get("accessionNumber", []),
        recent.get("primaryDocument", []),
    ):
        if form in SEC_FORMS and document:
            folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}"
            return {
                "form": form,
                "date": filed,
                "period": period,
                "accession": accession,
                "url": f"{folder}/{document}",
                "index_url": f"{folder}/{accession}-index.htm",
            }
    return {}


def filing_text(raw):
    """A filing's HTML -> plain text on one line."""
    text = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else raw
    text = re.sub(r"(?is)<ix:header>.*?</ix:header>", " ", text)  # hidden XBRL data
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text).replace("\xa0", " ").replace("’", "'")
    return re.sub(r"\s+", " ", text).strip()


# Where management's discussion starts and ends, by form: 10-K Item 7 (to Item 7A or 8),
# 10-Q Item 2 (to Item 3 or 4), 20-F Item 5 (to Item 6). The table of contents matches
# too (with the next item right after it), so the longest match is the real section.
MDA_SECTIONS = (
    (
        r"item\s*7\s*[.:\-–—]?\s*management'?s\s+discussion\s+and\s+analysis",
        r"item\s*7a\b|item\s*8\s*[.:\-–—]?\s*financial\s+statements",
    ),
    (
        r"item\s*2\s*[.:\-–—]?\s*management'?s\s+discussion\s+and\s+analysis",
        r"item\s*3\s*[.:\-–—]?\s*quantitative|item\s*4\s*[.:\-–—]?\s*controls",
    ),
    (
        r"item\s*5\s*[.:\-–—]?\s*operating\s+and\s+financial\s+review",
        r"item\s*6\s*[.:\-–—]?\s*directors",
    ),
)
# Some reports (big banks' 10-Qs) have no item headings; their discussion opens like this.
MDA_OPENINGS = re.compile(
    r"(?i)(?:the following|this) (?:is )?management'?s discussion and analysis|"
    r"management'?s discussion and analysis of (?:the )?financial condition and results of operations "
    r"(?:\(\S+\) )?(?:of|for) [A-Z]"
)
BOILERPLATE = re.compile(
    r"(?i)(forward-looking|should be read (?:together|in conjunction)|safe harbor|private securities litigation|"
    r"risk factors|table of contents|\bthis section\b|this item\b|form 10-[kq] \||^\W*\d+\W*$|"
    r"refer to|incorporated (?:herein )?by reference|see (?:note|part|item)|actual (?:future )?results|"
    r"these statements|you should read|independently verif|due to rounding|all references to|"
    r"statements that .we believe|third-party providers)"
)


def mda_section(text):
    """(start, end) of management's discussion in a filing's text, or None."""
    best = None
    for start_pattern, end_pattern in MDA_SECTIONS:
        ends = [m.start() for m in re.finditer(f"(?i){end_pattern}", text)]
        for match in re.finditer(f"(?i){start_pattern}", text):
            end = next((e for e in ends if e > match.end()), len(text))
            if best is None or end - match.end() > best[1] - best[0]:
                best = (match.end(), end)
    if best and best[1] - best[0] >= 3000:
        return best
    match = MDA_OPENINGS.search(text)
    if match:
        return match.start(), min(len(text), match.start() + 120_000)
    return None


def _reads_as_prose(text):
    """False for table-of-contents lines (many page numbers) and cross-references."""
    if re.match(r"\W{0,3}(?:”|\"|—)", text) or re.search(r"\bItem \d|TABLE OF CONTENTS", text):
        return False
    digits = sum(ch.isdigit() for ch in text)
    return digits <= 0.15 * max(len(text), 1)


def mda_excerpt(text, chars=EXCERPT_CHARS, liquidity_chars=LIQUIDITY_CHARS):
    """The start of management's discussion of results (skipping legal boilerplate),
    plus the start of its liquidity part. "" when the filing has no such section."""
    span = mda_section(text)
    if span is None:
        return ""
    section = text[span[0] : span[1]]
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z(“\"])", section)
    kept, size = [], 0
    for sentence in sentences:
        if size >= chars:
            break
        words = sentence.split()
        if len(words) < 6 or BOILERPLATE.search(sentence):
            continue
        kept.append(sentence)
        size += len(sentence) + 1
    excerpt = " ".join(kept)[:chars]
    liquidity = list(re.finditer(r"(?i)liquidity and capital resources", section))
    # The first mention that starts a passage of its own, not a cross-reference or the
    # table of contents.
    for match in liquidity:
        following = section[match.end() : match.end() + liquidity_chars]
        if len(following.split()) > 150 and _reads_as_prose(following[:300]):
            excerpt += " [...] Liquidity and capital resources: " + following.strip()
            break
    return excerpt.strip()


def fetch_filing(ticker, ciks, saved):
    """The latest SEC report for a stock, with the excerpt. Reuses the saved excerpt
    when the filing hasn't changed (only one small request then)."""
    cik = ciks.get(normalize_ticker(ticker))
    if not cik:
        return {}
    filing = latest_filing(cik)
    if not filing:
        return {}
    if saved and saved.get("accession") == filing["accession"] and "excerpt" in saved:
        filing["excerpt"] = saved["excerpt"]
        return filing
    filing["excerpt"] = mda_excerpt(filing_text(sec_get(filing["url"])))
    return filing


# --- AI takeaways ----------------------------------------------------------------------

COMMENTARY_PROMPT = (
    "You are a stock analyst writing for beginner investors. You are given a company's "
    "financial statements for the last few fiscal years (numbers in US dollars unless noted) "
    "and, when available, an excerpt of management's discussion from its latest SEC report.\n"
    "Write short, plain takeaways: everyday words, no jargon (explain a term in a few words if "
    "you must), specific numbers and trends, no filler, third person. Only use the numbers and "
    "text given; do not invent facts. You are told today's date: the report describes the past, "
    "so anything it says is \"expected\" or \"planned\" for a date before today has already "
    "happened or not; don't present it as upcoming.\n\n"
    "Reply with a JSON object with these keys:\n"
    '"income": 2-3 points (an array of strings, each at most 25 words) on the income statement: '
    "is revenue growing or shrinking, are margins widening or narrowing, is it profitable.\n"
    '"balance": 2-3 points on the latest balance sheet: cash versus debt, whether it can pay its '
    "bills, how that changed from the year before.\n"
    '"cash_flow": 2-3 points on cash flow: does the business bring in cash, how much it spends '
    "on investment, buybacks and dividends, and whether that looks sustainable.\n"
    '"filing": 2-4 points on what management says in the report excerpt: what drove results, '
    "plans, risks or one-offs they call out. An empty array if there is no excerpt.\n"
    '"summary": one sentence on the overall financial health.'
)


def compact_statements(financials):
    """The statements as {statement: {row label: {period: "1.2B"}}} for the AI."""
    from .formatting import human_format

    compact = {}
    for key, _ in STATEMENTS:
        table = financials.get(key) or {}
        periods = table.get("periods", [])
        rows = {}
        for row in table.get("rows", []):
            rows[row["label"]] = {
                period: (None if value is None else (round(value, 2) if row["kind"] == "eps" else human_format(value)))
                for period, value in zip(periods, row["values"])
            }
        if rows:
            compact[key] = rows
    return compact


def commentary_inputs(report_financials, filing):
    """A fingerprint of what the takeaways are written from; they're redone when it changes."""
    basis = json.dumps(
        [COMMENTARY_VERSION, compact_statements(report_financials), filing.get("accession")], sort_keys=True
    )
    return hashlib.sha1(basis.encode()).hexdigest()


def _points(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [" ".join(str(item).split()) for item in value if str(item).strip()][:4]


def write_commentary(client, model, ticker, company, financials, filing):
    payload = {
        "today": date.today().isoformat(),
        "ticker": ticker,
        "company": company,
        "statements": compact_statements(financials),
        "latest_report": (
            {"form": filing.get("form"), "filed": filing.get("date"), "excerpt": filing.get("excerpt", "")}
            if filing.get("excerpt")
            else None
        ),
    }
    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": COMMENTARY_PROMPT}, {"role": "user", "content": json.dumps(payload)}],
        response_format={"type": "json_object"},
    )
    reply = json.loads(response.choices[0].message.content or "{}")
    return {
        "income": _points(reply.get("income")),
        "balance": _points(reply.get("balance")),
        "cash_flow": _points(reply.get("cash_flow")),
        "filing": _points(reply.get("filing")) if filing.get("excerpt") else [],
        "summary": " ".join(str(reply.get("summary") or "").split()),
        "updated": display_timestamp(),
        "model": model,
    }


# --- The weekly job --------------------------------------------------------------------


def reports_to_update(tickers=None, max_age_days=REFRESH_DAYS):
    """Tickers whose report is missing or older than max_age_days, biggest companies first."""
    stocks = StockInfo.objects.order_by(F("mkt_cap").desc(nulls_last=True), "name")
    if tickers:
        stocks = stocks.filter(name__in=tickers)
    names = list(stocks.values_list("name", flat=True))
    if tickers:
        return names
    cutoff = datetime.now(UTC) - timedelta(days=max_age_days)
    fresh = set(
        CompanyReport.objects.filter(updated__gte=cutoff, financials_updated__isnull=False).values_list("name", flat=True)
    )
    return [name for name in names if name not in fresh]


def _has_statements(financials):
    return any((financials.get(key) or {}).get("rows") for key, _ in STATEMENTS)


def update_reports(tickers=None, limit=None, max_age_days=REFRESH_DAYS, with_ai=True):
    """Fetch statements, holders and the latest SEC report for each stock that needs it,
    then have the AI write takeaways where the statements or the report changed."""
    names = reports_to_update(tickers, max_age_days)
    if limit:
        names = names[:limit]
    log.info("Reports: %d stocks to update", len(names))
    summary = {"updated": 0, "failed": 0, "sec_failed": 0, "ai_written": 0, "ai_failed": 0}
    try:
        ciks = sec_ticker_map()
    except Exception as error:
        log.warning("SEC ticker list failed: %s", error)
        ciks = {}

    client = model = None
    if with_ai and settings.OPENAI_API_KEY:
        from openai import OpenAI

        client = OpenAI(api_key=settings.OPENAI_API_KEY, max_retries=4, timeout=120)
        model = settings.OPENAI_MODEL
    companies = dict(StockInfo.objects.filter(name__in=names).values_list("name", "company_name"))

    def fetch(name, saved_filing):
        financials, holders = fetch_yahoo_parts(name)
        try:
            filing = fetch_filing(name, ciks, saved_filing)
            sec_ok = True
        except Exception as error:
            log.debug("SEC filing failed for %s: %s", name, error)
            filing, sec_ok = saved_filing or {}, False
        return financials, holders, filing, sec_ok

    with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as fetchers, ThreadPoolExecutor(max_workers=AI_WORKERS) as writers:
        for start in range(0, len(names), CHUNK):
            chunk = names[start : start + CHUNK]
            saved = {r.name: r for r in CompanyReport.objects.filter(name__in=chunk)}
            futures = {
                name: fetchers.submit(fetch, name, saved[name].filing if name in saved else {}) for name in chunk
            }
            to_write = []
            for name, future in futures.items():
                try:
                    financials, holders, filing, sec_ok = future.result()
                except Exception as error:
                    log.warning("Report failed for %s: %s", name, error)
                    summary["failed"] += 1
                    continue
                summary["sec_failed"] += not sec_ok
                report = saved.get(name) or CompanyReport(name=name)
                if _has_statements(financials) or not _has_statements(report.financials or {}):
                    report.financials = financials
                if holders.get("institutions") or holders.get("funds") or not report.holders:
                    report.holders = holders
                report.filing = filing
                report.financials_updated = date.today()
                report.updated = datetime.now(UTC)
                report.save()
                summary["updated"] += 1
                inputs = commentary_inputs(report.financials, report.filing)
                if client and (_has_statements(report.financials) or report.filing.get("excerpt")):
                    if inputs != report.commentary_inputs:
                        to_write.append((report, inputs))
            ai_futures = [
                (report, inputs, writers.submit(
                    write_commentary, client, model, report.name, companies.get(report.name, ""),
                    report.financials, report.filing,
                ))
                for report, inputs in to_write
            ]
            for report, inputs, future in ai_futures:
                try:
                    commentary = future.result()
                except Exception as error:
                    log.warning("AI takeaways failed for %s: %s", report.name, error)
                    summary["ai_failed"] += 1
                    if _out_of_credits(error):
                        client = None  # out of credits: keep fetching, stop writing
                    continue
                CompanyReport.objects.filter(name=report.name).update(commentary=commentary, commentary_inputs=inputs)
                summary["ai_written"] += 1
            log.info(
                "Reports: %d/%d done (%d AI takeaways written)", start + len(chunk), len(names), summary["ai_written"]
            )
    return summary
