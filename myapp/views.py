"""Views for the Analynix website."""

import json
from datetime import date, timedelta
import math
import random
from urllib.parse import quote

from django.conf import settings
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .grading import GRADES, LOW_GRADES, NO_GRADE, TOP_GRADES
from .models import CompanyReport, GroupStats, StockInfo, StockSummary, grade_button
from .display import price_return, squeeze_verdict, statement_tables
from .stats import PERFORMANCE_MORE, SHARES_ROWS, VALUATION_MORE, fact_number, fact_rows
from .pipeline.news import recent_news
from .pipeline.quotes import current_price

STOCKS_PER_PAGE = 100

def index(request):
    """Home page. The search box starts out filled with the top-rated stock."""
    top_stock = (
        StockInfo.objects.filter(overall_grade__in=TOP_GRADES)
        .order_by("-overall_grade_num")
        .values_list("name", flat=True)
        .first()
    )
    return render(request, "index.html", {"stock": top_stock or ""})


def about(request):
    return render(request, "about.html")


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
    }
    return render(request, "overview.html", context)


def comparable_companies(stock, count=COMPARABLES):
    """The best-rated stocks in the same industry (or sector, if the industry is small),
    with this stock first, and their price histories for the comparison chart."""
    rated = StockSummary.objects.exclude(overall_grade=NO_GRADE).exclude(name=stock.name)
    peers = list(rated.filter(industry=stock.industry).order_by("-overall_score", "name")[:count])
    scope = "industry"
    if len(peers) < 3:
        peers = list(rated.filter(sector=stock.sector).order_by("-overall_score", "name")[:count])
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


def beststocks(request):
    """Stocks graded B or better, best first."""
    return _stock_list(request, "beststocks.html", TOP_GRADES, "-overall_score", "best_stock_list")


def worststocks(request):
    """Stocks graded D or worse, worst first."""
    return _stock_list(request, "worststocks.html", LOW_GRADES, "overall_score", "worst_stock_list")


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
    tickers = list(StockInfo.objects.exclude(overall_grade=NO_GRADE).values_list("name", flat=True))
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


def shortsqueeze(request):
    """The stocks with the most days to cover (shares sold short / average daily volume)."""
    stocks, filters = _filtered(request, StockSummary.objects.filter(dtc__isnull=False), short_float=True)
    rows = list(stocks.order_by("-dtc", "name")[:SQUEEZE_LIST_SIZE])
    _add_grade_buttons(rows)
    return render(request, "shortsqueeze.html", {"stocks": rows, "filters": filters})


def _stock_list(request, template, grades, order, list_name):
    stocks, filters = _filtered(request, StockSummary.objects.filter(overall_grade__in=grades))
    page_obj = Paginator(stocks.order_by(order, "name"), STOCKS_PER_PAGE).get_page(request.GET.get("page"))
    rows = list(page_obj.object_list)
    _add_grade_buttons(rows)
    return render(request, template, {"page_obj": page_obj, list_name: rows, "filters": filters})


def _add_grade_buttons(rows):
    for stock in rows:
        stock.grade_buttons = {
            field: grade_button(getattr(stock, field))
            for field in ("overall_grade", "performance_grade", "valuation_grade", "ai_grade")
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
