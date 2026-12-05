"""Headlines for each stock, plus the company facts the AI analyst reads.

For every stock, each night:

* finviz's quote page (one request) gives the latest headlines, the company
  profile, recent analyst rating changes and a few extra statistics;
* Yahoo Finance gives more headlines, most with a thumbnail picture.

Headlines are merged with the ones already saved, so the page keeps a rolling
week of news (NEWS_DAYS) instead of only the latest handful.
"""

import logging
import time
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db.models import F

from myapp.models import StockInfo

from .formatting import clean_text

log = logging.getLogger(__name__)

NEWS_DAYS = 7  # how far back the news feed goes
MAX_HEADLINES = 40  # per stock, newest first
YAHOO_HEADLINES = 20
ANALYST_RATINGS = 6  # most recent rating changes kept for the AI analyst

NEW_YORK = ZoneInfo("America/New_York")

# finviz quote-page statistics passed to the AI analyst (not shown or graded).
KEY_FACTS = (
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

    profile = clean_text(_quietly(page.ticker_description) or "")
    return {"headlines": headlines, "ratings": ratings, "facts": facts, "profile": profile}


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


def fetch_yahoo_news(ticker, count=YAHOO_HEADLINES):
    """Headlines from Yahoo Finance, with thumbnails where Yahoo has one."""
    import yfinance as yf  # slow import; only needed here

    return [item for item in (parse_yahoo_item(raw) for raw in yf.Ticker(ticker).get_news(count=count) or []) if item]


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


def recent_news(saved, days=NEWS_DAYS):
    """The saved headlines from the past `days` days, newest first (for the stock page)."""
    if not isinstance(saved, list):
        return []
    return merge_news(saved, [], days=days)


# --- The nightly job ---------------------------------------------------------------


def update_news(tickers=None, limit=None, delay=None):
    """Refresh headlines (and the facts for the AI analyst) for each stock."""
    from finvizfinance.exceptions import FinvizBlockedError

    from .fundamentals import with_block_retries

    delay = settings.SCRAPE_DELAY_SECONDS if delay is None else delay
    # Biggest companies first: the most looked-at pages are fresh soonest.
    names = tickers or list(StockInfo.objects.order_by(F("mkt_cap").desc(nulls_last=True), "name").values_list("name", flat=True))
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
        try:
            fresh += fetch_yahoo_news(ticker)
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
