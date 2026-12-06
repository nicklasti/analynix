"""Headlines for each stock, plus the company facts the AI analyst reads.

For every stock, each night:

* finviz's quote page (one request) gives the latest headlines, the company
  profile, recent analyst rating changes and a few extra statistics;
* Yahoo Finance gives more headlines, most with a thumbnail picture.

Headlines are merged with the ones already saved, so the page keeps a rolling
week of news (NEWS_DAYS) instead of only the latest handful.
"""

import logging
import re
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import F

from myapp.models import CompanyReport, StockInfo

from .formatting import clean_text

log = logging.getLogger(__name__)

NEWS_DAYS = 7  # how far back the news feed goes
MAX_HEADLINES = 40  # per stock, newest first
YAHOO_HEADLINES = 20
ANALYST_RATINGS = 20  # most recent analyst rating changes kept (the AI reads the first AI_RATINGS)
AI_RATINGS = 6

NEW_YORK = ZoneInfo("America/New_York")

# finviz quote-page statistics passed to the AI analyst (not shown or graded).
AI_FACTS = (
    "Index",
    "Dividend TTM",
    "Dividend %",
    "ROA",
    "ROE",
    "ROIC",
    "Gross Margin",
    "Oper. Margin",
    "Debt/Eq",
    "LT Debt/Eq",
    "Current Ratio",
    "EPS next 5Y",
    "Sales Q/Q",
    "EPS Q/Q",
    "Insider Own",
    "Insider Trans",
    "Inst Own",
    "Recom",
    "Target Price",
    "52W High",
    "52W Low",
    "Perf YTD",
    "Perf Year",
    "Earnings",
    "Employees",
)

# Everything kept from the finviz statistics table: the AI's facts plus the extra rows
# the stock page shows (under "show more", in Shares and in the short-squeeze box).
KEY_FACTS = AI_FACTS + (
    "Enterprise Value",
    "Book/sh",
    "Cash/sh",
    "Dividend Est.",
    "Dividend Gr. 3/5Y",
    "Payout",
    "P/C",
    "P/FCF",
    "EV/EBITDA",
    "EV/Sales",
    "Quick Ratio",
    "EPS next Y",
    "EPS this Y",
    "EPS past 3/5Y",
    "Sales past 3/5Y",
    "EPS Y/Y TTM",
    "Sales Y/Y TTM",
    "EPS/Sales Surpr.",
    "Inst Trans",
    "Profit Margin",
    "Shs Outstand",
    "Shs Float",
    "Short Float",
    "Short Ratio",
    "Short Interest",
    "Option/Short",
    "Volatility W",
    "Volatility M",
    "RSI (14)",
    "Rel Volume",
    "Avg Volume",
    "Volume",
    "Perf Week",
    "Perf Month",
    "Perf Quarter",
    "Perf Half Y",
    "Perf 3Y",
    "Perf 5Y",
    "Perf 10Y",
    "SMA20",
    "SMA50",
    "SMA200",
    "IPO",
    "Country",
    "Exchange",
)

INSIDER_TRADES = 40  # most recent insider trades kept


# --- finviz ------------------------------------------------------------------


def fetch_finviz_page(ticker):
    """Headlines, profile, analyst ratings and key facts from the finviz quote page."""
    from finvizfinance.quote import finvizfinance  # slow import; only needed here

    page = finvizfinance(ticker)  # the one request; the rest parses it
    headlines = []
    frame = _quietly(page.ticker_news)
    if frame is not None and not frame.empty:
        for row in frame.to_dict("records"):
            title = clean_text(row.get("Title"))
            if title:
                headlines.append(
                    {
                        "Article": title,
                        "Source": clean_text(row.get("Source")),
                        "Link": safe_link(clean_text(row.get("Link"))),
                        "Date": _iso(row.get("Date")),
                    }
                )

    ratings = []
    frame = _quietly(page.ticker_outer_ratings)
    if frame is not None and not frame.empty:
        for row in frame.head(ANALYST_RATINGS).to_dict("records"):
            when = row.get("Date")
            ratings.append(
                {
                    "date": when.strftime("%Y-%m-%d") if hasattr(when, "strftime") else clean_text(when),
                    "action": clean_text(row.get("Status")),
                    "firm": clean_text(row.get("Outer")),
                    "rating": clean_text(row.get("Rating")),
                    "price_target": clean_text(row.get("Price")),
                }
            )

    facts = {}
    fundament = _quietly(page.ticker_fundament) or {}
    for key in KEY_FACTS:
        value = clean_text(fundament.get(key))
        if value and value != "-":
            facts[key] = value

    insiders = []
    frame = _quietly(page.ticker_inside_trader)
    if frame is not None and not frame.empty:
        insiders = [trade for trade in map(parse_insider_trade, frame.head(INSIDER_TRADES).to_dict("records")) if trade]

    profile = clean_text(_quietly(page.ticker_description) or "")
    return {"headlines": headlines, "ratings": ratings, "facts": facts, "profile": profile, "insiders": insiders}


def _number(value):
    """A number from a finviz table cell (NaN, '-' and blanks -> None)."""
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return None if number != number else number  # NaN


def parse_insider_trade(row):
    """One row of finviz's insider-trading table -> the dict the stock page shows."""
    name = clean_text(row.get("Insider Trading"))
    if not name:
        return None
    when = clean_text(row.get("Date"))
    try:
        when = datetime.strptime(when, "%b %d '%y").date().isoformat()
    except ValueError:
        pass
    shares, owned = _number(row.get("#Shares")), _number(row.get("#Shares Total"))
    return {
        "insider": name.title() if name.isupper() else name,
        "role": clean_text(row.get("Relationship")),
        "date": when,
        "type": clean_text(row.get("Transaction")),
        "price": _number(row.get("Cost")),
        "shares": int(shares) if shares is not None else None,
        "value": _number(row.get("Value ($)")),
        "owned": int(owned) if owned is not None else None,
        "link": safe_link(clean_text(row.get("SEC Form 4 Link"))).replace("http://", "https://", 1),
    }


def _quietly(parse):
    """One part of the quote page; a part finviz left out shouldn't lose the rest."""
    try:
        return parse()
    except Exception as error:  # finviz changes its page now and then
        log.debug("finviz: %s failed: %s", getattr(parse, "__name__", parse), error)
        return None


def safe_link(link):
    """An absolute http(s) URL, or "" (the page then shows the headline without a link)."""
    if link.startswith("/"):
        link = "https://finviz.com" + link
    return link if link.startswith(("https://", "http://")) else ""


# --- Yahoo Finance --------------------------------------------------------------


def fetch_yahoo_news(ticker, company="", count=YAHOO_HEADLINES):
    """Headlines from Yahoo Finance about this company, with thumbnails where Yahoo has one.

    Yahoo's feed for a stock mixes in general market stories (Bitcoin, ETFs, other
    companies), so only stories that name the company or ticker are kept.
    """
    import yfinance as yf  # slow import; only needed here

    keep = []
    for raw in yf.Ticker(ticker).get_news(count=count) or []:
        item = parse_yahoo_item(raw)
        if item and mentions_company(f"{item['Article']} {_yahoo_summary(raw)}", ticker, company):
            keep.append(item)
    return keep


# First words of company names too common to identify the company on their own.
GENERIC_FIRST_WORDS = {
    "american", "bank", "china", "community", "eastern", "federal", "first", "general", "global",
    "great", "international", "national", "new", "northern", "pacific", "royal", "southern",
    "the", "united", "western",
}


def company_keywords(ticker, company):
    """Words that show a headline is about this company: its ticker and the start of its name."""
    words = [w for w in re.split(r"[^A-Za-z0-9&'-]+", company or "") if w]
    if words and words[0].lower() == "the":
        words = words[1:]
    keywords = []
    if words:
        name = words[0]
        if (name.lower() in GENERIC_FIRST_WORDS or len(name) < 3) and len(words) > 1:
            name = f"{words[0]} {words[1]}"
        keywords.append(name.lower())
    return keywords, ticker if len(ticker) >= 2 else None


def mentions_company(text, ticker, company):
    """Whether text names the company (case-insensitive) or its ticker (as a whole word)."""
    names, symbol = company_keywords(ticker, company)
    lowered = text.lower()
    if any(re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", lowered) for name in names):
        return True
    return bool(symbol and re.search(rf"(?<![A-Za-z0-9]){re.escape(symbol)}(?![A-Za-z0-9])", text))


def _yahoo_summary(raw):
    content = raw.get("content") if isinstance(raw, dict) and isinstance(raw.get("content"), dict) else raw
    if not isinstance(content, dict):
        return ""
    return clean_text(content.get("summary") or content.get("description") or "")


def parse_yahoo_item(raw):
    """One yfinance news article -> our headline dict (None if it has no title or link)."""
    if not isinstance(raw, dict):
        return None
    content = raw.get("content") if isinstance(raw.get("content"), dict) else raw  # older yfinance: flat dict
    title = clean_text(content.get("title"))
    link = _url(content.get("clickThroughUrl")) or _url(content.get("canonicalUrl")) or _url(content.get("link"))
    if not title or not link.startswith(("https://", "http://")):
        return None
    provider = content.get("provider")
    source = provider.get("displayName") if isinstance(provider, dict) else content.get("publisher")
    published = content.get("pubDate") or content.get("displayTime")
    if not published and content.get("providerPublishTime"):
        published = datetime.fromtimestamp(content["providerPublishTime"], UTC).isoformat()
    return {
        "Article": title,
        "Source": clean_text(source) or "Yahoo Finance",
        "Link": link,
        "Date": _iso(published),
        "Image": _thumbnail(content.get("thumbnail")),
        "Via": "Yahoo",
    }


def _url(value):
    if isinstance(value, dict):
        value = value.get("url")
    return clean_text(value) if isinstance(value, str) else ""


def _thumbnail(thumbnail):
    """The small (170x128) version of the picture if there is one, else the original."""
    if not isinstance(thumbnail, dict):
        return ""
    resolutions = [r for r in thumbnail.get("resolutions") or [] if isinstance(r, dict) and r.get("url")]
    for wanted in ("170x128", None):
        for resolution in resolutions:
            if wanted is None or resolution.get("tag") == wanted:
                url = resolution["url"]
                return url if url.startswith("https://") else ""
    url = thumbnail.get("originalUrl") or ""
    return url if url.startswith("https://") else ""


# --- Dates and merging -----------------------------------------------------------


def _iso(value):
    """A headline time as 'YYYY-MM-DDTHH:MM' New York time ('' if unknown)."""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ""
        try:
            value = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return text[:16]
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(NEW_YORK)  # finviz times are already New York time
        return value.strftime("%Y-%m-%dT%H:%M")
    if isinstance(value, date):
        return value.isoformat()
    return ""


def _key(item):
    """Two headlines are the same story if they have the same title (ignoring case and punctuation)."""
    return "".join(ch for ch in item.get("Article", "").lower() if ch.isalnum())


def merge_news(saved, fresh, today=None, days=NEWS_DAYS, limit=MAX_HEADLINES):
    """Saved + fresh headlines from the past `days`, one per story, newest first."""
    today = today or datetime.now(NEW_YORK).date()
    cutoff = (today - timedelta(days=days)).isoformat()
    stories = {}
    for item in list(fresh) + [i for i in saved or [] if isinstance(i, dict)]:
        key = _key(item)
        if not key or not item.get("Date") or item["Date"][:10] < cutoff:
            continue
        if key in stories:
            kept = stories[key]
            for field in ("Image", "Link"):  # fill in what the first copy lacked
                if not kept.get(field) and item.get(field):
                    kept[field] = item[field]
            continue
        stories[key] = dict(item)
    return sorted(stories.values(), key=lambda item: item["Date"], reverse=True)[:limit]


def recent_news(saved, days=NEWS_DAYS, ticker="", company=""):
    """The saved headlines from the past `days` days, newest first (for the stock page).

    Given the ticker and company, Yahoo stories saved before Yahoo's feed was filtered
    (Dec 5, 2026: they have a picture but no "Via") that don't name the company are left out.
    """
    if not isinstance(saved, list):
        return []
    items = merge_news(saved, [], days=days)
    if ticker:
        items = [
            item
            for item in items
            if not (item.get("Image") and not item.get("Via"))
            or mentions_company(item.get("Article", ""), ticker, company)
        ]
    return items


# --- The nightly job ---------------------------------------------------------------


def update_news(tickers=None, limit=None, delay=None):
    """Refresh headlines (and the facts for the AI analyst) for each stock."""
    from finvizfinance.exceptions import FinvizBlockedError

    from .fundamentals import with_block_retries

    delay = settings.SCRAPE_DELAY_SECONDS if delay is None else delay
    # Biggest companies first: the most looked-at pages are fresh soonest.
    stocks = StockInfo.objects.order_by(F("mkt_cap").desc(nulls_last=True), "name")
    if tickers:
        stocks = stocks.filter(name__in=tickers)
    companies = dict(stocks.values_list("name", "company_name"))
    names = list(companies)
    if limit:
        names = names[:limit]
    updated, failed, finviz_failed, yahoo_failed = 0, 0, 0, 0
    for number, ticker in enumerate(names, start=1):
        fresh, changes = [], {}
        started = time.monotonic()
        try:
            page = with_block_retries(lambda: fetch_finviz_page(ticker), FinvizBlockedError, f"news for {ticker}")
        except FinvizBlockedError:
            log.error("finviz kept blocking us; stopping after %d stocks", number - 1)
            break
        except Exception as error:
            log.warning("finviz news failed for %s: %s", ticker, error)
            finviz_failed += 1
        else:
            fresh += page["headlines"]
            changes.update(analyst_ratings=page["ratings"], key_facts=page["facts"])
            if page["profile"]:
                changes["profile"] = page["profile"]
            if page.get("insiders") is not None:
                CompanyReport.objects.update_or_create(name=ticker, defaults={"insiders": page["insiders"]})
        try:
            fresh += fetch_yahoo_news(ticker, companies.get(ticker, ""))
        except Exception as error:
            log.warning("Yahoo news failed for %s: %s", ticker, error)
            yahoo_failed += 1
        if fresh or changes:
            saved = StockInfo.objects.filter(name=ticker).values_list("stock_news", flat=True).first()
            changes["stock_news"] = merge_news(saved if isinstance(saved, list) else [], fresh)
            StockInfo.objects.filter(name=ticker).update(**changes)
            updated += 1
        else:
            failed += 1
        if number % 100 == 0:
            log.info("News: %d/%d stocks done", number, len(names))
        # The pause is between finviz requests; the Yahoo request counts toward it.
        time.sleep(max(0.0, delay - (time.monotonic() - started)))
    return {"updated": updated, "failed": failed, "finviz_failed": finviz_failed, "yahoo_failed": yahoo_failed}
