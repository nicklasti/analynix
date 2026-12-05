"""Views for the Analynix website."""

import json
import math
import random
from urllib.parse import quote

from django.conf import settings
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .grading import LOW_GRADES, NO_GRADE, TOP_GRADES
from .models import StockInfo, grade_button
from .pipeline.news import recent_news
from .pipeline.quotes import current_price

STOCKS_PER_PAGE = 100

# Columns the Top/Low Rated tables need (skips the big price-history fields).
LIST_FIELDS = (
    "name",
    "company_name",
    "industry",
    "mkt_cap_short",
    "overall_grade",
    "overall_grade_num",
    "pe_grade",
    "pb_grade",
    "ps_grade",
)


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


def overview(request):
    """The page for one stock: price chart, metrics, grades, AI analysis and news."""
    ticker = request.GET.get("text", "").strip().upper()
    if not ticker:
        return redirect("index")
    stock = get_object_or_404(StockInfo, name=ticker)
    # Only show AI analyses from the current pipeline (they have an "as_of" date).
    # The 2023 ones discuss the old, miscalculated grades, so they'd contradict the page.
    analysis = stock.gpt_analysis if stock.ai_grade_counts else {}
    edgar = "https://www.sec.gov/edgar/search/#/q={}&filter_forms={}"
    context = {
        "stock": stock,
        "grades": stock.colorized_grades(),
        "chart": chart_series(stock),
        "ai": ai_for_display(analysis),
        "news": recent_news(stock.stock_news, ticker=stock.name, company=stock.company_name),
        "edgar_link_8k": edgar.format(quote(ticker), "8-K"),
        "edgar_link_10q": edgar.format(quote(ticker), "10-Q"),
        "edgar_link_10k": edgar.format(quote(ticker), "10-K"),
    }
    return render(request, "overview.html", context)


def beststocks(request):
    """Stocks graded B or better, best first."""
    return _stock_list(request, "beststocks.html", TOP_GRADES, "-overall_grade_num", "best_stock_list")


def worststocks(request):
    """Stocks graded D or worse, worst first."""
    return _stock_list(request, "worststocks.html", LOW_GRADES, "overall_grade_num", "worst_stock_list")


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


def shortsqueeze(request):
    """The stocks with the most days to cover (shares sold short / average daily volume)."""
    stocks = list(
        StockInfo.objects.filter(dtc__isnull=False)
        .order_by("-dtc", "name")
        .only("name", "company_name", "industry", "dtc", "short_float", "mkt_cap_short", "overall_grade")[
            :SQUEEZE_LIST_SIZE
        ]
    )
    for stock in stocks:
        stock.grade_buttons = {"overall_grade": grade_button(stock.overall_grade)}
    return render(request, "shortsqueeze.html", {"stocks": stocks})


def _stock_list(request, template, grades, order, list_name):
    stocks = StockInfo.objects.filter(overall_grade__in=grades).order_by(order, "name").only(*LIST_FIELDS)
    page_obj = Paginator(stocks, STOCKS_PER_PAGE).get_page(request.GET.get("page"))
    rows = list(page_obj.object_list)
    for stock in rows:
        stock.grade_buttons = {
            field: grade_button(getattr(stock, field))
            for field in ("overall_grade", "pe_grade", "pb_grade", "ps_grade")
        }
    return render(request, template, {"page_obj": page_obj, list_name: rows})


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
