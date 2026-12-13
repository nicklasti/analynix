"""Views for the Analynix website."""

import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo
import math
import random
from urllib.parse import quote

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import F
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .grading import GRADES, NO_GRADE
from .models import CompanyReport, GroupStats, SiteFact, StockInfo, StockSummary, grade_button
from .page_cache import cached_page
from .display import price_return, squeeze_verdict, statement_tables
from .stats import PERFORMANCE_MORE, SHARES_ROWS, VALUATION_MORE, fact_number, fact_rows
from .pipeline.market import today as market_today
from .pipeline.market import earnings_date, trending_ticker
from .pipeline.news import recent_news
from .pipeline.quotes import current_price

NEW_YORK = ZoneInfo("America/New_York")

STOCKS_PER_PAGE = 100

@cached_page
def index(request):
    """Home page. The search box starts out filled with this week's trending stock
    (picked with the daily market brief), or the top-rated one."""
    stock = trending_ticker() or (
        StockSummary.objects.filter(overall_rank__isnull=False).order_by("overall_rank").values_list("name", flat=True).first()
    )
    return render(request, "index.html", {"stock": stock or ""})


def _new_york(when):
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(NEW_YORK)


def about(request):
    from .management.commands.update_all import finished_marker, read_marker

    weeknight = None
    try:
        weeknight = datetime.fromisoformat(SiteFact.objects.get(key="weeknight_refresh").value)
    except (SiteFact.DoesNotExist, TypeError, ValueError):
        # Before the scheduler has recorded a run: when the weeknight calendar job last ran.
        calendar = SiteFact.objects.filter(key="economic_calendar").first()
        weeknight = calendar.updated if calendar else None
    try:
        saturday, _ = read_marker(finished_marker())
    except (OSError, ValueError):
        saturday = None
    return render(
        request,
        "about.html",
        {
            "version_date": date.fromisoformat(settings.SITE_VERSION_DATE),
            "weeknight_refresh": _new_york(weeknight),
            "saturday_refresh": _new_york(saturday),
        },
    )


def privacy(request):
    return render(request, "privacy.html")


def manifest(request):
    """Web app manifest: lets phones add the site to the home screen as an app."""
    return render(request, "pwa/manifest.webmanifest", content_type="application/manifest+json")


def service_worker(request):
    """Served from the site root so it covers every page."""
    response = render(request, "pwa/sw.js", content_type="text/javascript")
    response["Cache-Control"] = "no-cache"  # so changes to the worker reach phones quickly
    return response


def error_404_view(request, exception=None):
    return render(request, "404.html", status=404)


def ads_txt(request):
    """Google AdSense looks for /ads.txt at the root of the site."""
    path = settings.BASE_DIR / "static" / "ads.txt"
    if not path.exists():
        raise Http404
    return HttpResponse(path.read_text(), content_type="text/plain")


COMPARABLES = 5


@cached_page
def overview(request):
    """The page for one stock: price chart, metrics, grades, AI analysis, financials,
    comparable companies, analyst targets, insider trades, holders, news and shares."""
    ticker = request.GET.get("text", "").strip().upper()
    if not ticker:
        return redirect("index")
    stock = get_object_or_404(StockInfo, name=ticker)
    # Only show AI analyses from the current pipeline (they have an "as_of" date).
    # The 2023 ones discuss the old, miscalculated grades, so they'd contradict the page.
    analysis = stock.gpt_analysis if stock.ai_grade_counts else {}
    edgar = "https://www.sec.gov/edgar/search/#/q={}&filter_forms={}"
    facts = stock.key_facts if isinstance(stock.key_facts, dict) else {}
    groups = {g.key: g for g in GroupStats.objects.filter(key__in=[f"industry:{stock.industry}", f"sector:{stock.sector}"])}
    industry_stats, sector_stats = groups.get(f"industry:{stock.industry}"), groups.get(f"sector:{stock.sector}")
    report = CompanyReport.objects.filter(name=ticker).first() or CompanyReport(name=ticker)
    comparables, compare_chart = comparable_companies(stock)
    context = {
        "stock": stock,
        "grades": stock.colorized_grades(),
        "chart": chart_series(stock),
        "ai": ai_for_display(analysis),
        "news": recent_news(stock.stock_news, ticker=stock.name, company=stock.company_name),
        "edgar_link_8k": edgar.format(quote(ticker), "8-K"),
        "edgar_link_10q": edgar.format(quote(ticker), "10-Q"),
        "edgar_link_10k": edgar.format(quote(ticker), "10-K"),
        "performance_more": fact_rows(PERFORMANCE_MORE, facts, industry_stats, sector_stats),
        "valuation_more": fact_rows(VALUATION_MORE, facts, industry_stats, sector_stats),
        "shares_rows": fact_rows(SHARES_ROWS, facts, industry_stats, sector_stats),
        "facts": facts,
        "report": report,
        "statements": statement_tables(report.financials, report.commentary),
        "filing": report.filing if isinstance(report.filing, dict) else {},
        "commentary": report.commentary if isinstance(report.commentary, dict) else {},
        "holders": report.holders if isinstance(report.holders, dict) else {},
        "insiders": report.insiders if isinstance(report.insiders, list) else [],
        "comparables": comparables,
        "compare_chart": compare_chart,
        "targets": analyst_targets(stock, facts),
        "squeeze": squeeze_info(stock, facts),
        "earnings": earnings_info(facts),
    }
    return render(request, "overview.html", context)


def comparable_companies(stock, count=COMPARABLES):
    """The best-rated stocks in the same industry (or sector, if the industry is small),
    with this stock first, and their price histories for the comparison chart."""
    rated = StockSummary.objects.exclude(overall_grade=NO_GRADE).exclude(name=stock.name)
    peers = list(rated.filter(industry=stock.industry).order_by(F("overall_rank").asc(nulls_last=True), "name")[:count])
    scope = "industry"
    if len(peers) < 3:
        peers = list(rated.filter(sector=stock.sector).order_by(F("overall_rank").asc(nulls_last=True), "name")[:count])
        scope = "sector"
    if not peers:
        return {}, []
    this = StockSummary.objects.filter(name=stock.name).first()
    rows = ([this] if this else []) + peers
    _add_grade_buttons(rows)
    histories = {
        s.name: compare_series(s)
        for s in StockInfo.objects.filter(name__in=[r.name for r in rows]).only("name", "prices", "dates")
    }
    chart = []
    for row in rows:
        points = histories.get(row.name) or []
        row.is_this = row.name == stock.name
        row.one_year = price_return(points)
        if points:
            chart.append({"ticker": row.name, "name": row.company_name, "points": points})
    return {"rows": rows, "scope": scope, "group": stock.industry if scope == "industry" else stock.sector}, chart


def compare_series(stock, years=5):
    """Closing prices for the comparison chart: every day for the last 3 months, every
    5th trading day before that, back `years` years."""
    dates, prices = _price_series(stock)
    if not prices:
        return []
    last = dates[-1]
    start = f"{int(last[:4]) - years}{last[4:]}"
    daily_from = (date.fromisoformat(last) - timedelta(days=92)).isoformat()
    points = []
    for index, (day, price) in enumerate(zip(dates, prices)):
        if day < start or (day < daily_from and index % 5):
            continue
        points.append([day, price])
    return points


def earnings_info(facts, on=None):
    """The next (or, until it's announced, the last) earnings report from finviz's
    "Earnings" statistic: {"day", "timing", "upcoming", "days"}, or None."""
    on = on or market_today()
    parsed = earnings_date(facts.get("Earnings"), on)
    if not parsed:
        return None
    day, timing = parsed
    return {"day": day, "timing": timing, "upcoming": day >= on, "days": (day - on).days}


def analyst_targets(stock, facts):
    """The consensus target and recent rating changes, for the analyst box."""
    ratings = [r for r in (stock.analyst_ratings or []) if isinstance(r, dict)]
    target = fact_number(facts.get("Target Price"))
    upside = None
    if target and stock.stock_price:
        upside = 100 * (target - stock.stock_price) / stock.stock_price
    recommendation = fact_number(facts.get("Recom"))
    label = None
    if recommendation is not None:
        for limit, text in ((1.5, "Strong buy"), (2.5, "Buy"), (3.5, "Hold"), (4.5, "Sell"), (9, "Strong sell")):
            if recommendation <= limit:
                label = text
                break
    if not ratings and target is None and recommendation is None:
        return {}
    return {"ratings": ratings, "target": target, "upside": upside, "recommendation": recommendation, "label": label}


def squeeze_info(stock, facts):
    """The short-squeeze box: the numbers, the stock's place on the list and a plain verdict."""
    verdict = squeeze_verdict(stock.short_float_float if stock.short_float_float else None, stock.dtc)
    rank = total = None
    if stock.dtc is not None:
        listed = StockSummary.objects.filter(dtc__isnull=False)
        rank = listed.filter(dtc__gt=stock.dtc).count() + 1
        total = listed.count()
    return {
        "verdict": verdict,
        "rank": rank,
        "total": total,
        "short_interest": facts.get("Short Interest"),
    }


# Ordered by the rank number itself, so the list always reads #1, #2, #3 (stocks whose
# scores round to the same number used to come out by name instead).
RANKING_ORDERS = (("best", "Best first", "overall_rank"), ("worst", "Worst first", "-overall_rank"))


@cached_page
def rankings(request):
    """Every rated stock by its overall rank (#1 = best), with the list filters."""
    stocks, filters = _filtered(request, StockSummary.objects.filter(overall_rank__isnull=False))
    order = next((o for o in RANKING_ORDERS if o[0] == request.GET.get("sort")), RANKING_ORDERS[0])
    if order[0] != "best":
        filters["query"] = "&".join(filter(None, [filters["query"], f"sort={order[0]}"]))
        filters["hidden"] = [("sort", order[0])]
    base = filters["base_query"]
    page_obj = Paginator(stocks.order_by(order[2], "name"), STOCKS_PER_PAGE).get_page(request.GET.get("page"))
    rows = list(page_obj.object_list)
    _add_grade_buttons(rows)
    context = {
        "page_obj": page_obj,
        "stocks": rows,
        "filters": filters,
        "tab_groups": [_tabs(base, {}, "sort", [(v, label) for v, label, _ in RANKING_ORDERS], order[0], "best")],
    }
    return render(request, "rankings.html", context)


def beststocks(request):
    """Old address of the top of the rankings."""
    return _moved(request, "rankings", {})


def worststocks(request):
    """Old address of the bottom of the rankings."""
    return _moved(request, "rankings", {"sort": "worst"})


def _tabs(base, keep, param, options, current, default):
    """Links for a row of tabs (e.g. Best first / Worst first) that keep the filters."""
    links = []
    for value, label in options:
        parts = [base] + [f"{k}={quote(v)}" for k, v in keep.items()]
        if value != default:
            parts.append(f"{param}={quote(value)}")
        query = "&".join(p for p in parts if p)
        links.append({"label": label, "href": f"?{query}" if query else "?", "active": value == current})
    return links


def _moved(request, name, extra):
    query = request.GET.copy()
    for key, value in extra.items():
        query[key] = value
    target = reverse(name) + (f"?{query.urlencode()}" if query else "")
    return redirect(target, permanent=True)


FLOW_SIDES = (
    ("buying", "Buying", "inst_flow__gt"),
    ("selling", "Selling", "inst_flow__lt"),
)
# (value, label, order when buying, order when selling)
FLOW_SORTS = (
    ("flow", "Most money", "-inst_flow", "inst_flow"),
    ("accumulation", "Accumulation", "-up_down_volume", "up_down_volume"),
    ("rank", "Best rated", "overall_rank", "overall_rank"),
)
# Without a size filter, companies under this are left out: on a tiny company a few
# small funds make a huge percentage change.
FLOW_MIN_MKT_CAP = 2e9


@cached_page
def fund_flows(request):
    """Stocks institutions (funds, pensions, banks) put the most money into, or pulled
    the most out of, last quarter (from their 13F filings, via finviz), with the daily
    accumulation grade from price and volume (see accumulation.py)."""
    side = next((s for s in FLOW_SIDES if s[0] == request.GET.get("side")), FLOW_SIDES[0])
    sort = next((s for s in FLOW_SORTS if s[0] == request.GET.get("sort")), FLOW_SORTS[0])
    stocks = StockSummary.objects.filter(**{side[2]: 0})
    if not request.GET.get("size"):
        stocks = stocks.filter(mkt_cap__gte=FLOW_MIN_MKT_CAP)
    stocks, filters = _filtered(request, stocks)
    extra = [f"side={side[0]}"] if side[0] != "buying" else []
    if sort[0] != "flow":
        extra.append(f"sort={sort[0]}")
    filters["query"] = "&".join(filter(None, [filters["query"], *extra]))
    filters["hidden"] = [tuple(item.split("=", 1)) for item in extra]
    field = sort[2] if side[0] == "buying" else sort[3]
    order = (F(field.lstrip("-")).desc(nulls_last=True) if field.startswith("-") else F(field).asc(nulls_last=True), "name")
    base = filters["base_query"]
    page_obj = Paginator(stocks.order_by(*order), STOCKS_PER_PAGE).get_page(request.GET.get("page"))
    rows = list(page_obj.object_list)
    _add_grade_buttons(rows)
    context = {
        "page_obj": page_obj,
        "stocks": rows,
        "filters": filters,
        "side": side[0],
        "min_size": not request.GET.get("size"),
        "tab_groups": [
            _tabs(base, {"sort": sort[0]} if sort[0] != "flow" else {}, "side", [(v, label) for v, label, _ in FLOW_SIDES], side[0], "buying"),
            _tabs(base, {"side": side[0]} if side[0] != "buying" else {}, "sort", [(v, label) for v, label, _, _ in FLOW_SORTS], sort[0], "flow"),
        ],
    }
    return render(request, "fund_flows.html", context)


@cached_page
def calendar(request):
    """The economic calendar (reports, Fed meetings, big earnings) and the AI's
    week-in-the-markets brief."""
    on = market_today()
    saved = SiteFact.get("economic_calendar", {}) or {}
    brief = SiteFact.get("market_brief", {}) or {}
    week_start = on - timedelta(days=on.weekday())
    days = {}
    for event in saved.get("events", []):
        if event.get("importance", 1) < 2 or event["date"] < (week_start - timedelta(days=7)).isoformat():
            continue
        days.setdefault(event["date"], []).append(event)
    fomc = [m for m in saved.get("fomc", []) if m["end"] >= on.isoformat()][:4]
    fed_days = {m["end"] for m in fomc}
    weeks = []
    for offset, title in ((-1, "Last week"), (0, "This week"), (1, "Next week"), (2, "In two weeks")):
        start = week_start + timedelta(weeks=offset)
        week_days = []
        for n in range(7):
            day = start + timedelta(days=n)
            iso = day.isoformat()
            events = days.get(iso, [])
            if offset in (-1, 2):
                events = [e for e in events if e.get("importance", 1) >= 3]  # just the big ones
            if events or iso in fed_days:
                week_days.append({"date": day, "iso": iso, "events": events, "fed": iso in fed_days, "today": day == on, "past": day < on})
        if week_days:
            weeks.append({"title": title, "days": week_days, "current": offset == 0})
    earnings = [e for e in saved.get("earnings", []) if e["date"] >= on.isoformat()]
    for item in earnings:
        item["day"] = date.fromisoformat(item["date"])
    context = {
        "brief": brief,
        "brief_date": date.fromisoformat(brief["date"]) if brief.get("date") else None,
        "weeks": weeks,
        "fomc": [{**m, "start_day": date.fromisoformat(m["start"]), "end_day": date.fromisoformat(m["end"])} for m in fomc],
        "earnings": earnings[:40],
        "today": on,
    }
    return render(request, "calendar.html", context)


def live_quote(request):
    """The current price of one stock as JSON; the stock page calls this to stay live."""
    ticker = request.GET.get("text", "").strip().upper()
    stock = get_object_or_404(StockInfo.objects.only("name", "stock_price", "price_updated_at"), name=ticker)
    price, as_of = current_price(stock)
    response = JsonResponse({"ticker": stock.name, "price": price, "as_of": as_of.isoformat() if as_of else None})
    response["Cache-Control"] = "no-store"
    return response


def random_stock(request):
    """A random rated stock's page (the "random stock" button on the home page)."""
    # From the small summary table: scanning the full stock table took over 30 seconds.
    tickers = list(StockSummary.objects.filter(overall_rank__isnull=False).values_list("name", flat=True))
    if not tickers:
        return redirect("index")
    response = redirect(f"{reverse('overview')}?text={quote(random.choice(tickers))}")
    response["Cache-Control"] = "no-store"  # a new pick every time
    return response


SQUEEZE_LIST_SIZE = 100

# Market-cap bands for the list filters: (value in the URL, label, lowest, highest).
SIZES = (
    ("mega", "Mega (over $200B)", 200e9, None),
    ("large", "Large ($10B to $200B)", 10e9, 200e9),
    ("mid", "Mid ($2B to $10B)", 2e9, 10e9),
    ("small", "Small ($300M to $2B)", 300e6, 2e9),
    ("micro", "Micro (under $300M)", None, 300e6),
)
SHORT_FLOAT_MINIMUMS = ("5", "10", "20", "30")


@cached_page
def shortsqueeze(request):
    """The stocks with the most days to cover (shares sold short / average daily volume)."""
    stocks, filters = _filtered(request, StockSummary.objects.filter(dtc__isnull=False), short_float=True)
    rows = list(stocks.order_by("-dtc", "name")[:SQUEEZE_LIST_SIZE])
    _add_grade_buttons(rows)
    return render(request, "shortsqueeze.html", {"stocks": rows, "filters": filters})


def _add_grade_buttons(rows):
    for stock in rows:
        stock.grade_buttons = {
            field: grade_button(getattr(stock, field))
            for field in ("overall_grade", "performance_grade", "valuation_grade", "ai_grade", "accumulation_grade")
        }


def grades_at_least(grade):
    """The grades from A+ down to `grade` ([] if it isn't a grade)."""
    return list(GRADES[: GRADES.index(grade) + 1]) if grade in GRADES else []


def _filtered(request, stocks, short_float=False):
    """Apply the list filters in the URL (?industry=...&perf=B&...) to a StockSummary query.

    Returns (query, filters) where filters is what the filter form needs.
    """
    query = request.GET
    chosen = {}
    industry = query.get("industry", "").strip()
    if industry:
        stocks = stocks.filter(industry=industry)
        chosen["industry"] = industry
    for param, field in (("overall", "overall_grade"), ("perf", "performance_grade"), ("val", "valuation_grade"), ("ai", "ai_grade")):
        allowed = grades_at_least(query.get(param, ""))
        if allowed:
            stocks = stocks.filter(**{f"{field}__in": allowed})
            chosen[param] = query[param]
    size = next((s for s in SIZES if s[0] == query.get("size")), None)
    if size:
        _, _, low, high = size
        if low is not None:
            stocks = stocks.filter(mkt_cap__gte=low)
        if high is not None:
            stocks = stocks.filter(mkt_cap__lt=high)
        chosen["size"] = size[0]
    if short_float and query.get("short") in SHORT_FLOAT_MINIMUMS:
        # short_float_float is stored as a fraction (0.25 = 25%).
        stocks = stocks.filter(short_float_float__gte=float(query["short"]) / 100)
        chosen["short"] = query["short"]
    filters = {
        "chosen": chosen,
        "count": len(chosen),
        "industries": list(
            StockSummary.objects.exclude(industry="").order_by("industry").values_list("industry", flat=True).distinct()
        ),
        "grades": GRADES,
        "grade_params": (("overall", "Rating"), ("perf", "Performance"), ("val", "Valuation"), ("ai", "AI grade")),
        "sizes": [(value, label) for value, label, _, _ in SIZES],
        "short_minimums": SHORT_FLOAT_MINIMUMS if short_float else (),
        # The current filters as a query string, for the page links.
        "query": "&".join(f"{key}={quote(value)}" for key, value in chosen.items()),
    }
    filters["base_query"] = filters["query"]
    return stocks, filters


def _price_series(stock):
    """(dates, closing prices) with gaps removed. Old rows stored prices as a JSON string."""
    prices, dates = stock.prices, stock.dates
    if isinstance(prices, str):
        prices = json.loads(prices)
    if not isinstance(prices, list) or not isinstance(dates, list):
        return [], []
    pairs = [
        (day, round(price, 2))
        for day, price in zip(dates, prices)
        if isinstance(price, (int, float)) and not math.isnan(price)
    ]
    return [day for day, _ in pairs], [price for _, price in pairs]


# Daily closes for the last DAILY_YEARS years; before that one close a week is plenty
# for the chart and keeps the page small.
DAILY_YEARS = 5


def chart_series(stock):
    """[[date, close], ...] for the price chart, oldest first ([] when there's no history)."""
    dates, prices = _price_series(stock)
    if not prices:
        return []
    cutoff = f"{int(dates[-1][:4]) - DAILY_YEARS}{dates[-1][4:]}"
    series = []
    for index, (day, price) in enumerate(zip(dates, prices)):
        if day < cutoff and index % 5:
            continue
        series.append([day, price])
    return series


SWOT_PARTS = (
    ("strengths", "Strengths"),
    ("weaknesses", "Weaknesses"),
    ("opportunities", "Opportunities"),
    ("threats", "Threats"),
)


def _as_list(value):
    """A list of non-empty strings, from a list or a single string."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def ai_for_display(analysis):
    """The AI write-up in the shape the stock page shows ({} when there is none).

    Write-ups from before December 2026 have two combined SWOT fields
    ("sando", "weakt") and call the thesis "assesment"; they're shown as they are
    until the next run replaces them.
    """
    if not analysis or not analysis.get("grade"):
        return {}
    swot = []
    for key, label in SWOT_PARTS:
        items = _as_list(analysis.get(key))
        if items:
            swot.append({"key": key, "label": label, "items": items})
    if not swot:
        legacy = (("strengths", "Strengths & opportunities", "sando"), ("weaknesses", "Weaknesses & threats", "weakt"))
        swot = [
            {"key": key, "label": label, "items": _as_list(analysis.get(field))}
            for key, label, field in legacy
            if _as_list(analysis.get(field))
        ]
    return {
        "bottom_line": analysis.get("bottom_line", ""),
        "metrics": analysis.get("metrics", ""),
        "swot": swot,
        "thesis": analysis.get("thesis") or analysis.get("assesment", ""),
        "news": analysis.get("news", ""),
        "updated": analysis.get("update_time", ""),
        "model": analysis.get("model", ""),
    }


PREVIEW_SECONDS = 24 * 3600


def _preview_response(key, make):
    from django.core.cache import cache

    data = cache.get(key)
    if data is None:
        data = make()
        cache.set(key, data, PREVIEW_SECONDS)
    response = HttpResponse(data, content_type="image/png")
    response["Cache-Control"] = f"public, max-age={PREVIEW_SECONDS}"
    return response


def preview_page(request, page):
    """Link preview picture for a list page (or the default one)."""
    from .previews import PAGES, page_card

    if page not in PAGES:
        raise Http404
    return _preview_response(f"preview:page:{page}", lambda: page_card(page))


def preview_stock(request, ticker):
    """Link preview picture for a stock page: ticker, company, grade and rank."""
    from .previews import stock_card

    stock = StockSummary.objects.filter(name=ticker.upper()).first()
    if stock is None:
        return preview_page(request, "default")
    total = StockSummary.objects.filter(overall_rank__isnull=False).count() if stock.overall_rank else None
    industry = " · ".join(part for part in (stock.sector, stock.industry) if part)
    grade = stock.overall_grade if stock.overall_grade in GRADES else None
    key = f"preview:stock:{stock.name}:{grade}:{stock.overall_rank}:{total}"
    return _preview_response(
        key, lambda: stock_card(stock.name, stock.company_name, industry, grade, stock.overall_rank, total)
    )
