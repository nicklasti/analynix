"""The market around every stock: the economic calendar, the Fed's meetings, the week's
big stories and the stock everyone is talking about.

Once a day (before the AI write-ups):

* finviz's economic calendar gives this week's and next week's US reports (jobs,
  inflation, retail sales, ...) with the forecast, the result and the one before;
* the Federal Reserve's site gives its meeting dates for this year and next;
* finviz's market news page gives the day's top business headlines;
* one small OpenAI request turns the headlines, the calendar and the week's biggest
  moves into a short "week in the markets" brief and picks the trending stock.

The brief and the calendar are shown on the calendar page, and every AI write-up is
given them, with today's date, so it knows what is going on and what has already
happened. Saved in SiteFact under "economic_calendar" and "market_brief".
"""

import json
import logging
import re
from datetime import date, datetime, timedelta

import requests
from django.conf import settings
from django.db.models import F

from myapp.models import SiteFact, StockInfo, StockSummary
from myapp.stats import fact_number

from .news import NEW_YORK, recent_news

log = logging.getLogger(__name__)

CALENDAR_URL = "https://finviz.com/calendar/economic"
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; stock-research-bot)"}
CALENDAR_WEEKS = 3  # this week and the next two
KEEP_PAST_DAYS = 14  # past events stay on the calendar page this long
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)

BRIEF_VERSION = 3
MARKET_HEADLINES = 60
BIG_COMPANIES = 60  # whose own headlines and weekly moves the brief reads
MIN_TRENDING_CAP = 10e9


def today():
    return datetime.now(NEW_YORK).date()


# --- Economic calendar ----------------------------------------------------------------


def calendar_entries(start, end):
    """finviz's economic calendar between two dates: [{...}] as finviz sends them."""
    from finvizfinance.util import web_scrap

    soup = web_scrap(CALENDAR_URL, params={"dateFrom": start.isoformat(), "dateTo": end.isoformat()})
    for tag in soup.find_all("script"):
        raw = tag.string or tag.get_text() or ""
        if '"entries"' not in raw:
            continue
        brace = raw.find("{")
        try:
            data = json.loads(raw[brace:])
        except ValueError:
            continue
        economic = data.get("economic") or data.get("data") or {}
        if isinstance(economic, dict) and isinstance(economic.get("entries"), list):
            return economic["entries"]
    raise ValueError("finviz economic calendar: no entries on the page")


def clean_event(entry):
    """One finviz calendar entry -> what the calendar page and the AI need."""
    when = str(entry.get("date") or "")
    if len(when) < 10:
        return None
    importance = entry.get("importance")
    try:
        importance = int(importance)
    except (TypeError, ValueError):
        importance = 1
    return {
        "id": entry.get("calendarId"),
        "date": when[:10],
        "time": "" if entry.get("allDay") or len(when) < 16 else when[11:16],
        "event": str(entry.get("event") or "").strip(),
        "importance": importance,
        "period": entry.get("reference") or "",
        "actual": entry.get("actual") or "",
        "forecast": entry.get("forecast") or entry.get("teforecast") or "",
        "previous": entry.get("previous") or "",
    }


def fomc_meetings(html, after=None):
    """The Fed's meeting dates from its calendar page: [{"start", "end", "projections"}].

    The page lists each year under "<year> FOMC Meetings", then "January 27-28",
    "March 17-18*" (* = with economic projections) or "April 30-May 1".
    """
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    month = "|".join(MONTHS)
    meetings = []
    sections = list(re.finditer(r"(\d{4}) FOMC Meetings", text))
    for index, section in enumerate(sections):
        year = int(section.group(1))
        end_at = sections[index + 1].start() if index + 1 < len(sections) else len(text)
        body = text[section.end() : end_at]
        pattern = rf"\b({month})(?:/({month}))? (\d{{1,2}})-(?:({month}) )?(\d{{1,2}})(\*?)"
        for match in re.finditer(pattern, body):
            first_month = MONTHS.index(match.group(1)) + 1
            last_month = MONTHS.index(match.group(4) or match.group(2) or match.group(1)) + 1
            try:
                start = date(year, first_month, int(match.group(3)))
                end = date(year, last_month, int(match.group(5)))
            except ValueError:
                continue
            if end < start:
                continue
            meeting = {"start": start.isoformat(), "end": end.isoformat(), "projections": bool(match.group(6))}
            if meeting not in meetings:
                meetings.append(meeting)
    meetings.sort(key=lambda m: m["start"])
    if after:
        meetings = [m for m in meetings if m["end"] >= after.isoformat()]
    return meetings


def earnings_date(text, on):
    """finviz's "Earnings" statistic ("Jan 29 AMC") -> (date, "before"/"after" the open
    or ""), placing it in the year that puts it nearest `on`; None if unreadable."""
    match = re.match(r"^([A-Z][a-z]{2}) (\d{1,2})(?: (AMC|BMO))?", str(text or "").strip())
    if not match:
        return None
    try:
        month = datetime.strptime(match.group(1), "%b").month
        candidates = [date(on.year + shift, month, int(match.group(2))) for shift in (-1, 0, 1)]
    except ValueError:
        return None
    day = min(candidates, key=lambda d: abs((d - on).days))
    timing = {"AMC": "after the close", "BMO": "before the open"}.get(match.group(3) or "", "")
    return day, timing


def report_date(facts, saved, on):
    """The stock's earnings date as (date, timing, upcoming): finviz's date if it's still
    ahead, else Yahoo's next date (CompanyReport.earnings["next"]) if it has one, else
    finviz's past date. None if neither source has a date."""
    parsed = earnings_date((facts or {}).get("Earnings") if isinstance(facts, dict) else None, on)
    if parsed and parsed[0] >= on:
        return parsed[0], parsed[1], True
    upcoming = (saved or {}).get("next") if isinstance(saved, dict) else None
    if isinstance(upcoming, dict) and upcoming.get("date"):
        try:
            day = date.fromisoformat(upcoming["date"])
        except ValueError:
            day = None
        if day and day >= on:
            return day, "", True
    if parsed:
        return parsed[0], parsed[1], False
    return None


def upcoming_earnings(on, days=14, min_cap=2e9):
    """Big companies reporting earnings in the next `days` days, biggest first."""
    rows = (
        StockInfo.objects.filter(mkt_cap__gte=min_cap)
        .order_by(F("mkt_cap").desc(nulls_last=True))
        .values_list("name", "company_name", "mkt_cap_short", "key_facts")
    )
    found = []
    for name, company, cap, facts in rows:
        if not isinstance(facts, dict):
            continue
        parsed = earnings_date(facts.get("Earnings"), on)
        if parsed and on <= parsed[0] <= on + timedelta(days=days):
            found.append({"ticker": name, "company": company, "date": parsed[0].isoformat(), "timing": parsed[1], "mkt_cap": cap})
    return found


def update_calendar():
    """Refresh the saved economic calendar. Keeps the last two weeks' results."""
    now = today()
    monday = now - timedelta(days=now.weekday())
    saved = SiteFact.get("economic_calendar", {}) or {}
    events = {e["id"]: e for e in saved.get("events", []) if e.get("id") is not None}
    fetched = 0
    for week in range(CALENDAR_WEEKS):
        start = monday + timedelta(weeks=week)
        try:
            for entry in calendar_entries(start - timedelta(days=1), start + timedelta(days=6)):
                event = clean_event(entry)
                if event and event["id"] is not None:
                    events[event["id"]] = event
                    fetched += 1
        except Exception as error:  # one week missing shouldn't lose the rest
            log.warning("Economic calendar for the week of %s failed: %s", start, error)
    oldest = (now - timedelta(days=KEEP_PAST_DAYS)).isoformat()
    kept = sorted((e for e in events.values() if e["date"] >= oldest), key=lambda e: (e["date"], e["time"], e["event"]))
    fomc = saved.get("fomc", [])
    try:
        response = requests.get(FED_URL, headers=HEADERS, timeout=30)
        response.raise_for_status()
        fomc = fomc_meetings(response.text) or fomc
    except Exception as error:
        log.warning("Fed meeting calendar failed: %s", error)
    calendar = {
        "events": kept,
        "fomc": fomc,
        "earnings": upcoming_earnings(now),
        "updated": now.isoformat(),
    }
    SiteFact.put("economic_calendar", calendar)
    log.info("Economic calendar: %d events fetched, %d kept, %d Fed meetings", fetched, len(kept), len(fomc))
    return calendar


def key_events(calendar, on, days_back=7, days_ahead=14, min_importance=3):
    """The important reports around `on` (for the AI), oldest first."""
    start = (on - timedelta(days=days_back)).isoformat()
    end = (on + timedelta(days=days_ahead)).isoformat()
    events = [
        {k: e[k] for k in ("date", "event", "period", "actual", "forecast", "previous") if e.get(k)}
        for e in calendar.get("events", [])
        if start <= e["date"] <= end and e.get("importance", 1) >= min_importance
    ]
    fed = [m for m in calendar.get("fomc", []) if start <= m["end"] and m["start"] <= end]
    for meeting in fed:
        events.append({"date": meeting["end"], "event": "Fed interest-rate decision (FOMC meeting ends)"})
    return sorted(events, key=lambda e: e["date"])


# --- The week in the markets -----------------------------------------------------------

BRIEF_PROMPT = (
    "You are a markets editor writing a short brief for beginner investors on a stock "
    "website. You are given today's date, today's top business headlines, headlines about the "
    "biggest companies, how the biggest stocks moved this week, and the economic calendar "
    "(reports with forecast and actual numbers, and Fed meetings). Only use facts from what "
    "you are given; never invent events or numbers. Mind the dates: something dated before "
    "today has already happened. Plain words, short sentences, no hype.\n\n"
    "Reply with a JSON object:\n"
    '"headline": one sentence summing up the market mood this week.\n'
    '"summary": 3-5 sentences on what moved markets this week and why.\n'
    '"themes": 3-5 objects {"title": 2-5 words, "detail": 1-2 sentences} for the big stories '
    "(companies, sectors, the economy, rates, politics) an investor should keep in mind.\n"
    '"trending": 5-8 objects, most talked-about first, for the stocks from the '
    '"trending_candidates" list that are most in the news or moving most this week: {"ticker", '
    '"why": 1-2 sentences on what is going on with the company and why it is in focus, '
    '"sentiment": how it is being discussed and traded this week, exactly one of "bullish", '
    '"bearish" or "mixed"}.'
)


def _big_company_news(on, count=BIG_COMPANIES):
    rows = (
        StockInfo.objects.filter(mkt_cap__isnull=False)
        .order_by(F("mkt_cap").desc(nulls_last=True))
        .values_list("name", "company_name", "mkt_cap", "stock_news", "key_facts")[:count]
    )
    since = (on - timedelta(days=4)).isoformat()
    news, moves = [], []
    for name, company, cap, saved, facts in rows:
        items = [i for i in recent_news(saved or [], days=max(5, (date.today() - on).days + 5), ticker=name, company=company) if (i.get("Date") or "") >= since]
        for item in items[:3]:
            news.append({"ticker": name, "date": (item.get("Date") or "")[:10], "title": item.get("Article")})
        week = fact_number((facts or {}).get("Perf Week")) if isinstance(facts, dict) else None
        if week is not None:
            moves.append({"ticker": name, "company": company, "week_change_pct": week, "headlines": len(items)})
    return news, moves


def trending_candidates(moves, count=25):
    """The big stocks most in the news or moving most this week."""
    scored = sorted(moves, key=lambda m: m["headlines"] * 2 + abs(m["week_change_pct"]), reverse=True)
    return scored[:count]


def market_headlines(count=MARKET_HEADLINES):
    from finvizfinance.news import News

    frame = News().get_news()["news"]
    return [{"time": str(row["Date"]), "title": str(row["Title"]), "source": str(row["Source"])} for _, row in frame.head(count).iterrows()]


def write_brief(client, model, on, calendar, headlines, news, moves):
    candidates = trending_candidates(moves)
    payload = {
        "today": on.isoformat(),
        "weekday": on.strftime("%A"),
        "top_headlines_today": headlines,
        "big_company_headlines": news,
        "biggest_stocks_this_week": sorted(moves, key=lambda m: abs(m["week_change_pct"]), reverse=True)[:20],
        "economic_calendar": key_events(calendar, on, days_back=7, days_ahead=14, min_importance=2),
        "trending_candidates": [c["ticker"] for c in candidates],
    }
    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": BRIEF_PROMPT}, {"role": "user", "content": json.dumps(payload)}],
        response_format={"type": "json_object"},
    )
    reply = json.loads(response.choices[0].message.content or "{}")
    themes = [
        {"title": str(t.get("title", "")).strip(), "detail": str(t.get("detail", "")).strip()}
        for t in reply.get("themes") or []
        if isinstance(t, dict) and t.get("title")
    ][:5]
    by_ticker = {c["ticker"]: c for c in candidates}
    trending, seen = [], set()
    for item in reply.get("trending") or []:
        if not isinstance(item, dict):
            continue
        ticker = str(item.get("ticker") or "").upper().strip()
        if ticker not in by_ticker or ticker in seen:
            continue  # only real candidates, once each
        seen.add(ticker)
        sentiment = str(item.get("sentiment") or "").lower().strip()
        trending.append({
            "ticker": ticker,
            "company": by_ticker[ticker].get("company", ""),
            "week_change_pct": by_ticker[ticker].get("week_change_pct"),
            "why": str(item.get("why") or item.get("reason") or "").strip(),
            "sentiment": sentiment if sentiment in ("bullish", "bearish", "mixed") else "mixed",
        })
    trending = trending[:8]
    first = trending[0] if trending else {"ticker": candidates[0]["ticker"] if candidates else "", "why": ""}
    return {
        "date": on.isoformat(),
        "headline": str(reply.get("headline") or "").strip(),
        "summary": str(reply.get("summary") or "").strip(),
        "themes": themes,
        "trending_stocks": trending,
        # The top one, for the home page.
        "trending": {"ticker": first["ticker"], "reason": first.get("why", "")},
        "model": model,
        "version": BRIEF_VERSION,
    }


SPOTLIGHT_POOL = 400  # biggest stocks whose week of headlines Spotlight reads
SPOTLIGHT_SIZE = 40  # picks per side at most
SPOTLIGHT_PROMPT = (
    "You pick stocks for the Spotlight page of a stock website for beginner investors. "
    "You get today's date and, for each of the biggest US stocks, its move this week and "
    "this week's headlines. Only use what you are given; never invent news.\n\n"
    "Reply with a JSON object:\n"
    '"loved": up to 40 objects, most talked-about first, for stocks getting attention this '
    "week for good reasons (strong results, big deals, upgrades, new products, a rally on "
    'real news): {"ticker", "why": one short sentence, under 18 words, on what happened, '
    '"strength": 1-10, how strong the news is for the stock (10 = huge, like a blowout quarter '
    'or a buyout; 1 = minor), "detail": 2-3 short plain sentences with more context: the key '
    'numbers, why it matters, what to watch next}.\n'
    '"hated": up to 40 objects, same form (strength = how bad the news is), for stocks getting heat this week: misses, cut '
    "outlooks, lawsuits, probes, downgrades, valuation worries, a sector sell-off, or a fall "
    "on real news. Look hard: most weeks have as many stocks under fire as in favor.\n"
    "The why must match the list: good news in loved, bad news in hated. "
    "Aim for 20-40 in each list."
)


def spotlight_candidates(on, count=SPOTLIGHT_POOL):
    """The biggest stocks with this week's headlines and move, for Spotlight."""
    rows = (
        StockInfo.objects.filter(mkt_cap__isnull=False)
        .order_by(F("mkt_cap").desc(nulls_last=True))
        .values_list("name", "company_name", "stock_news", "key_facts")[:count]
    )
    since = (on - timedelta(days=7)).isoformat()
    out = []
    for name, company, saved, facts in rows:
        items = [i for i in recent_news(saved or [], days=max(8, (date.today() - on).days + 8), ticker=name, company=company) if (i.get("Date") or "") >= since]
        if not items:
            continue
        week = fact_number((facts or {}).get("Perf Week")) if isinstance(facts, dict) else None
        out.append({"ticker": name, "company": company, "week_change_pct": week, "headline_count": len(items), "headlines": [str(i.get("Article") or "")[:140] for i in items[:4]]})
    return out


def write_spotlight(client, model, on):
    """{"loved": [...], "hated": [...]} picked from the week's headlines."""
    candidates = spotlight_candidates(on)
    if not candidates:
        return None
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SPOTLIGHT_PROMPT},
            {"role": "user", "content": json.dumps({"today": on.isoformat(), "stocks": candidates})},
        ],
        response_format={"type": "json_object"},
    )
    reply = json.loads(response.choices[0].message.content or "{}")
    by_ticker = {c["ticker"]: c for c in candidates}
    seen, lists = set(), {}
    for side in ("loved", "hated"):
        picks = []
        for item in reply.get(side) or []:
            if not isinstance(item, dict):
                continue
            ticker = str(item.get("ticker") or "").upper().strip()
            if ticker not in by_ticker or ticker in seen:
                continue
            seen.add(ticker)
            try:
                strength = min(10, max(1, int(item.get("strength") or 5)))
            except (TypeError, ValueError):
                strength = 5
            picks.append({"ticker": ticker, "company": by_ticker[ticker]["company"], "why": str(item.get("why") or "").strip(),
                          "detail": str(item.get("detail") or "").strip(), "strength": strength, "buzz": by_ticker[ticker].get("headline_count", 1)})
        lists[side] = picks[:SPOTLIGHT_SIZE]
    return lists


def spotlight_bars(tickers):
    """Hourly candles [open, high, low, close] for the past 5 trading days, per ticker, for
    the Spotlight mini charts. One Yahoo download for the whole list."""
    import yfinance as yf

    if not tickers:
        return {}
    frame = yf.download(list(tickers), period="5d", interval="1h", auto_adjust=True, group_by="ticker",
                        threads=True, progress=False, multi_level_index=True)
    bars = {}
    for ticker in tickers:
        try:
            rows = frame[ticker][["Open", "High", "Low", "Close"]].dropna()
        except KeyError:
            continue
        candles = [[round(float(v), 4) for v in row] for row in rows.itertuples(index=False)]
        if len(candles) >= 2:
            bars[ticker] = candles
    return bars


def save_spotlight_bars():
    brief = SiteFact.get("market_brief", {}) or {}
    tickers = [p["ticker"] for side in ("loved", "hated") for p in brief.get(side) or [] if isinstance(p, dict) and p.get("ticker")]
    try:
        bars = spotlight_bars(tickers)
    except Exception as error:
        log.warning("Spotlight candles failed: %s", error)
        return
    if bars:
        SiteFact.put("spotlight_bars", bars)


def update_market(with_ai=True):
    """Refresh the economic calendar and the week-in-the-markets brief."""
    on = today()
    calendar = update_calendar()
    try:
        headlines = market_headlines()
    except Exception as error:
        log.warning("finviz market news failed: %s", error)
        headlines = []
    news, moves = _big_company_news(on)
    brief = SiteFact.get("market_brief", {}) or {}
    if with_ai and settings.OPENAI_API_KEY and (headlines or news):
        from openai import OpenAI

        client = OpenAI(api_key=settings.OPENAI_API_KEY, max_retries=4, timeout=120)
        try:
            brief = write_brief(client, settings.OPENAI_MODEL, on, calendar, headlines, news, moves)
        except Exception as error:
            log.warning("Market brief failed: %s", error)
    if not (brief.get("trending") or {}).get("ticker"):
        candidates = trending_candidates(moves)
        if candidates:
            brief = {**brief, "trending": {"ticker": candidates[0]["ticker"], "reason": ""}}
    if with_ai and settings.OPENAI_API_KEY and brief:
        from openai import OpenAI

        try:
            lists = write_spotlight(OpenAI(api_key=settings.OPENAI_API_KEY, max_retries=4, timeout=180), settings.OPENAI_MODEL, on)
            if lists:
                brief = {**brief, **lists}
        except Exception as error:
            log.warning("Spotlight failed: %s", error)
    if brief:
        SiteFact.put("market_brief", brief)
        save_spotlight_bars()
    log.info("Market brief: %s; trending %s", brief.get("date"), (brief.get("trending") or {}).get("ticker"))
    return {"events": len(calendar["events"]), "brief": brief.get("date"), "trending": (brief.get("trending") or {}).get("ticker")}


def market_context(on=None):
    """What every AI write-up is told about the world (shared, so it is sent first and
    the model provider can reuse it across stocks)."""
    on = on or today()
    brief = SiteFact.get("market_brief", {}) or {}
    calendar = SiteFact.get("economic_calendar", {}) or {}
    context = {
        "today": on.isoformat(),
        "weekday": on.strftime("%A"),
        "market_this_week": {k: brief.get(k) for k in ("date", "headline", "summary", "themes") if brief.get(k)},
        "economic_calendar": key_events(calendar, on),
    }
    return context


def trending_ticker():
    """The stock the home page suggests: this week's trending one, if it has a rating."""
    ticker = ((SiteFact.get("market_brief", {}) or {}).get("trending") or {}).get("ticker")
    if ticker and StockSummary.objects.filter(name=ticker).exists():
        return ticker
    return None
