"""Views for the Analynix website."""

import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo
import math
import random
import re
from urllib.parse import quote

from django.conf import settings
from django.core.paginator import Paginator
from django.db.models import F, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .grading import GRADES, NO_GRADE
from .models import CompanyReport, GroupStats, SiteFact, StockInfo, StockSummary, grade_button
from .page_cache import cached_page
from .display import price_return, squeeze_verdict, statement_tables
from .stats import PERFORMANCE_MORE, SHARES_ROWS, VALUATION_MORE, fact_number, fact_rows
from .pipeline.formatting import human_format, percent
from .pipeline.market import today as market_today
from .pipeline.market import report_date, trending_ticker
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
    rated = StockSummary.objects.filter(overall_rank__isnull=False)
    best = list(rated.order_by("overall_rank").values_list("name", "overall_grade")[:TAPE_SIZE])
    worst = list(rated.order_by("-overall_rank").values_list("name", "overall_grade")[:TAPE_SIZE])
    return render(request, "index.html", {"stock": stock or "", "tapes": ticker_tapes(best, worst)})


TAPE_SIZE = 20


def ticker_tapes(best, worst):
    """The two scrolling rows on the home page: [(label, css, [{"name", "grade", "price", "change"}])]."""
    names = [name for name, _ in best + worst]
    moves = {}
    for info in StockInfo.objects.filter(name__in=names).only("name", "prices", "dates"):
        _, closes = _price_series(info)
        if len(closes) >= 2 and closes[-2]:
            moves[info.name] = (closes[-1], closes[-1] / closes[-2] - 1)

    def items(rows):
        out = []
        for name, grade in rows:
            if name not in moves:
                continue
            price, change = moves[name]
            out.append({"name": name, "grade": grade_button(grade), "price": f"{price:,.2f}", "change": change,
                        "change_text": f"{abs(change) * 100:.2f}%"})
        return out

    tapes = [("top rated", "tape-best", items(best)), ("lowest rated", "tape-worst", items(worst))]
    return [tape for tape in tapes if tape[2]]


def _new_york(when):
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(NEW_YORK)


TRACK_SERIES = (  # (key, label, css class) for the growth chart, drawn in this order
    ("SPY", "S&P 500", "tr-spy"),
    ("F", "F grades", "tr-f"),
    ("A", "A grades", "tr-a"),
)
GROUP_KEYS = ("A", "B", "C", "D", "F")
TRACK_ROWS = (
    ("A", "A grades"), ("B", "B grades"), ("C", "C grades"), ("D", "D grades"), ("F", "F grades"),
    ("all", "All graded stocks"), ("SPY", "S&P 500"), ("QQQ", "Nasdaq-100"), ("IWM", "Russell 2000"),
)


def pct(value, digits=1, sign=True):
    """0.1234 -> '+12.3%'; None -> '–'."""
    if value is None:
        return "–"
    return f"{value * 100:{'+' if sign else ''}.{digits}f}%"


def growth_chart(months, curves, width=640, height=300):
    """Lines for growth of $10,000 on a log scale, with yearly ticks and dollar gridlines."""
    left, right, top, bottom = 58, 92, 12, 28
    keys = [key for key, _, _ in TRACK_SERIES if curves.get(key)]
    values = [v for key in keys for v in curves[key] if v > 0] + [10000.0]
    if not months or not values:
        return None
    low, high = math.log(min(values)), math.log(max(values))
    if high - low < 0.1:
        high = low + 0.1
    count = len(months)

    def x(i):
        return left + (width - left - right) * (i + 1) / count

    def y(value):
        return top + (height - top - bottom) * (high - math.log(max(value, 1))) / (high - low)

    lines = []
    for key, label, css in TRACK_SERIES:
        points = curves.get(key) or []
        if not points:
            continue
        path = [f"{left:.1f},{y(10000):.1f}"] + [f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(points)]
        lines.append({"key": key, "label": label, "css": css, "points": " ".join(path),
                      "end_y": y(points[-1]), "end": f"${points[-1] / 1000:,.0f}k"})
    # Keep the end labels from overlapping.
    lines_sorted = sorted(lines, key=lambda line: line["end_y"])
    for before, line in zip(lines_sorted, lines_sorted[1:]):
        line["end_y"] = max(line["end_y"], before["end_y"] + 13)
    grid = []
    for amount in (5000, 10000, 20000, 40000, 80000, 160000, 320000, 640000):
        if low - 0.05 <= math.log(amount) <= high + 0.05:
            grid.append({"y": y(amount), "label": f"${amount // 1000}k"})
    years = []
    for i, month in enumerate(months):
        if month.endswith("-01-31"):
            years.append({"x": x(i), "label": f"'{month[2:4]}"})
    return {"width": width, "height": height, "left": left, "right_x": width - right, "lines": lines,
            "grid": grid, "years": years, "label_x": width - right + 6, "base": height - bottom + 16}


def regression_verdict(overall):
    """One plain sentence on whether the overall score predicted returns."""
    p, spread = overall.get("spread_p"), overall.get("spread_annual")
    if p is None or spread is None:
        return ""
    if p < 0.05 and spread > 0:
        return f"The best-scored fifth of stocks beat the worst fifth by {pct(spread, sign=False)} a year. Statistically, that's very unlikely to be luck."
    if p < 0.05:
        return f"The best-scored fifth of stocks trailed the worst fifth by {pct(-spread, sign=False)} a year."
    return f"The best-scored fifth of stocks beat the worst fifth by {pct(spread, sign=False)} a year, but a gap that size could still be luck."


@cached_page
def track_record(request):
    """How the grades did: a back-test since 2013 against the indexes, with the
    statistics, and the live record from the weekly grade snapshots."""
    saved = SiteFact.get("track_record", {}) or {}
    test = saved.get("backtest") or {}
    stats = test.get("stats") or {}
    rows = []
    for key, label in TRACK_ROWS:
        st = stats.get(key)
        if not st or st.get("total") is None:
            continue
        spy_cagr = (stats.get("SPY") or {}).get("cagr") or 0
        rows.append({
            "label": label, "index": key in ("SPY", "QQQ", "IWM", "all"), "cagr": pct(st.get("cagr")),
            "beats": key in GROUP_KEYS and (st.get("cagr") or 0) > spy_cagr,
            "trails": key in GROUP_KEYS and (st.get("cagr") or 0) < spy_cagr,
            "grew": f"${10000 * (1 + st['total']):,.0f}", "drop": pct(st.get("max_drawdown"), 0),
            "beat_months": pct(st.get("beat_months"), 0, sign=False) if key in GROUP_KEYS else "",
        })
    yearly = []
    for year, row in (test.get("yearly") or {}).items():
        spy_year = row.get("SPY") or 0
        yearly.append({"year": year, "cells": [
            {"value": pct(row.get(k), 0), "css": ("up" if (row.get(k) or 0) > spy_year else "down") if k == "A" else ""}
            for k in ("A", "F", "SPY")
        ]})
    live = saved.get("live") or {}
    live_rows = []
    for key, label in TRACK_ROWS:
        if key in (live.get("total") or {}):
            live_rows.append({"label": label, "index": key in ("SPY", "QQQ", "IWM"), "total": pct(live["total"][key])})
    headline = None
    if stats.get("A") and stats.get("SPY"):
        headline = {"a": pct(stats["A"].get("cagr")), "f": pct(stats.get("F", {}).get("cagr")),
                    "spy": pct(stats["SPY"].get("cagr")),
                    "a_beats": (stats["A"].get("cagr") or 0) > (stats["SPY"].get("cagr") or 0)}
    context = {
        "test": test,
        "start": date.fromisoformat(test["start"]) if test.get("start") else None,
        "end": date.fromisoformat(test["end"]) if test.get("end") else None,
        "headline": headline,
        "chart": growth_chart(test.get("months") or [], test.get("curves") or {}),
        "rows": rows,
        "yearly": yearly,
        "verdict": regression_verdict((test.get("regression") or {}).get("overall") or {}),
        "live": live,
        "live_since": date.fromisoformat(live["since"]) if live.get("since") else None,
        "live_rows": live_rows,
        "min_cap": f"${(test.get('settings') or {}).get('min_mkt_cap', 5e8) / 1e6:,.0f}M",
    }
    return render(request, "track_record.html", context)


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


QUALITY_TIPS = {
    "gross_profitability": "Yearly gross profit compared with everything the company owns. Higher means the business earns more from what it has.",
    "roe": "Yearly profit as a share of shareholders' equity.",
    "share_change": "How much the number of shares changed over the latest year. Lower is better: new shares dilute owners, buybacks shrink the count.",
    "asset_growth": "How fast the company's total assets grew over the latest year. Lower is better: fast expansion tends to be followed by weaker returns.",
    "momentum": "The stock's return over the past year, leaving out the latest month. Stocks that have risen tend to keep rising for a while.",
}


def quality_rows(stock):
    """The Quality table on a stock's page: label, value, peer median, grade, tip."""
    from myapp.grading import MOMENTUM, QUALITY_METRICS

    quality = stock.quality if isinstance(stock.quality, dict) else {}
    values, medians, grades = quality.get("values") or {}, quality.get("medians") or {}, quality.get("grades") or {}
    rows = []
    for metric in QUALITY_METRICS + (MOMENTUM,):
        value, median_value = values.get(metric.key), medians.get(metric.key)
        rows.append({
            "label": metric.label,
            "value": percent(value),
            "median": percent(median_value),
            "peers": "All stocks" if metric.peers == "market" else "",
            "grade": grade_button(grades.get(metric.key, "N/A")),
            "tip": QUALITY_TIPS[metric.key],
        })
    return rows


@cached_page
def overview(request):
    """The page for one stock: price chart, metrics, grades, AI analysis, financials,
    comparable companies, analyst targets, insider trades, holders, news and shares."""
    ticker = request.GET.get("text", "").strip().upper()
    if not ticker:
        return redirect("index")
    if not StockInfo.objects.filter(name=ticker).exists():
        # A company name typed in the search box ("nvidia"): go to the best match.
        matches = search_matches(ticker, limit=1)
        if matches:
            return redirect(f"{reverse('overview')}?text={quote(matches[0]['ticker'])}")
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
        "quality_rows": quality_rows(stock),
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
        "earnings": earnings_info(facts, saved=report.earnings),
        "earnings_call": call_highlights(report.earnings_call),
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


def earnings_info(facts, on=None, saved=None):
    """The earnings card: the next (or, until it's announced, the last) report date from
    finviz's "Earnings" statistic, and the past quarters' estimate vs reported EPS from
    Yahoo (CompanyReport.earnings) for the chart. None if there's neither."""
    on = on or market_today()
    saved = saved if isinstance(saved, dict) else {}
    info = {}
    upcoming = saved.get("next") or {}
    found = report_date(facts, saved, on)
    if found:
        day, timing, ahead = found
        info.update(day=day, timing=timing, upcoming=ahead, days=(day - on).days)
    if info.get("upcoming") and upcoming.get("estimate") is not None and upcoming.get("date", "")[:7] == info["day"].isoformat()[:7]:
        info["estimate"] = upcoming["estimate"]
    history = [q for q in saved.get("history", []) if q.get("actual") is not None and q.get("estimate") is not None]
    if history:
        coming = None
        if info.get("upcoming"):
            coming = {"date": info["day"].isoformat(), "estimate": info.get("estimate")}
        info["chart"] = earnings_chart(history, coming)
    return info or None


def call_highlights(call):
    """The last earnings call's Q&A highlights for the earnings card, or None."""
    if not isinstance(call, dict) or not call.get("highlights"):
        return None
    try:
        day = date.fromisoformat(call.get("date", ""))
    except ValueError:
        day = None
    return {**call, "day": day}


def earnings_chart(history, coming=None, width=560, height=210):
    """Positions for the beat/miss chart: per quarter, the estimate (hollow dot) and the
    reported EPS (green dot if it beat, red if it missed), then the next report (its
    date, and the estimate if there is one), with a few gridlines."""
    left, right, top, bottom = 48, 12, 14, 46
    values = [q["estimate"] for q in history] + [q["actual"] for q in history]
    if coming and coming.get("estimate") is not None:
        values.append(coming["estimate"])
    low, high = min(values), max(values)
    if high == low:
        low, high = low - 1, high + 1
    pad = (high - low) * 0.15
    low, high = low - pad, high + pad

    def y(value):
        return round(top + (high - value) / (high - low) * (height - top - bottom), 1)

    step = (width - left - right) / (len(history) + (1 if coming else 0))
    quarters = []
    for number, quarter in enumerate(history):
        x = round(left + step * (number + 0.5), 1)
        day = date.fromisoformat(quarter["date"])
        beat = quarter["actual"] >= quarter["estimate"]
        surprise = quarter.get("surprise")
        quarters.append({
            "x": x,
            "estimate_y": y(quarter["estimate"]),
            "actual_y": y(quarter["actual"]),
            "beat": beat,
            "label": f"{day:%b} '{day:%y}",
            "surprise": f"{surprise:+.0f}%" if surprise is not None and abs(surprise) < 1000 else ("Beat" if beat else "Miss"),
            "estimate": quarter["estimate"],
            "actual": quarter["actual"],
        })
    next_point = None
    if coming:
        day = date.fromisoformat(coming["date"])
        next_point = {
            "x": round(left + step * (len(history) + 0.5), 1),
            "estimate_y": y(coming["estimate"]) if coming.get("estimate") is not None else None,
            "estimate": coming.get("estimate"),
            "label": f"{day:%b} {day.day}",
        }
    grid = []
    for fraction in (0.15, 0.5, 0.85):
        value = high - (high - low) * fraction
        grid.append({"y": round(top + fraction * (height - top - bottom), 1), "label": f"{value:.2f}"})
    return {
        "width": width, "height": height, "left": left, "right": width - right,
        "label_y": height - bottom + 18, "surprise_y": height - bottom + 34,
        "quarters": quarters, "next": next_point, "grid": grid,
    }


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
# Rankings columns: (header, field, first direction, tooltip, css class).
RANKING_COLUMNS = {
    "rank": ("Rank", "overall_rank", "asc", "Overall rank among every rated stock", ""),
    "ticker": ("Stock", "name", "asc", "", ""),
    "company": ("Company", "company_name", "asc", "", "phone-hide"),
    "industry": ("Industry", "industry", "asc", "", "phone-hide"),
    "inind": ("In industry", "industry_rank", "asc", "Rank within its industry", "phone-hide"),
    "quality": ("Quality", "quality_grade", "asc", "Quality grade: gross profit / assets, return on equity, share count change and asset growth", ""),
    "perf": ("Perf.", "performance_grade", "asc", "Revenue, growth, earnings and margins compared with similar companies", ""),
    "val": ("Value", "valuation_grade", "asc", "P/E, PEG, P/S and P/B compared with similar companies (cheaper is better)", ""),
    "ai": ("AI", "ai_grade", "asc", "The AI analyst's grade", ""),
    "cap": ("Mkt Cap", "mkt_cap", "desc", "", "phone-hide"),
}


# Columns where no two stocks match, so a later sort column could never matter.
UNIQUE_COLUMNS = {"rank", "ticker", "company", "cap"}
MAX_SORTS = 3


def ranking_sorts(query):
    """The list's sort as [(column, "asc"|"desc")], first = most important.
    ?by=quality.asc,perf.desc; the older ?order=&dir= and ?sort=worst links still work."""
    chain = []
    for part in (query.get("by") or "").split(","):
        column, _, way = part.partition(".")
        if column in RANKING_COLUMNS and column not in dict(chain) and way in ("asc", "desc"):
            chain.append((column, way))
    if not chain and query.get("order") in RANKING_COLUMNS:
        way = query.get("dir")
        chain = [(query["order"], way if way in ("asc", "desc") else RANKING_COLUMNS[query["order"]][2])]
    if not chain and query.get("sort") == "worst":
        chain = [("rank", "desc")]
    return chain[:MAX_SORTS]


def tapped(chain, column):
    """The sort after tapping a header: a new column joins as the next tie-breaker (ahead of
    a column that can't tie); a picked one flips, then drops out."""
    ways = dict(chain)
    if column in ways:
        first = RANKING_COLUMNS[column][2]
        if ways[column] == first:
            return [(c, ("desc" if w == "asc" else "asc") if c == column else w) for c, w in chain]
        return [(c, w) for c, w in chain if c != column]
    chain = list(chain)
    spot = len(chain)
    if chain and chain[-1][0] in UNIQUE_COLUMNS:
        spot -= 1
    if column in UNIQUE_COLUMNS:
        chain = [(c, w) for c, w in chain if c not in UNIQUE_COLUMNS]
        spot = len(chain)
    chain.insert(spot, (column, RANKING_COLUMNS[column][2]))
    return chain[-MAX_SORTS:] if len(chain) > MAX_SORTS else chain


@cached_page
def rankings(request):
    """Every rated stock, 100 at a time (more load as you scroll), sorted by up to three
    columns in the order they were tapped."""
    from django.db.models import Case, IntegerField, Value, When

    stocks, filters = _filtered(request, StockSummary.objects.filter(overall_rank__isnull=False))
    chain = ranking_sorts(request.GET)
    order = []
    for column, way in chain or [("rank", "asc")]:
        field = RANKING_COLUMNS[column][1]
        if field.endswith("_grade"):
            # Grades sort best (A+) to worst; no grade goes last either way.
            name = f"sort_{column}"
            stocks = stocks.annotate(**{name: Case(*[When(**{field: g}, then=Value(i)) for i, g in enumerate(GRADES)], default=Value(None), output_field=IntegerField())})
            field = name
        order.append(F(field).asc(nulls_last=True) if way == "asc" else F(field).desc(nulls_last=True))
    page_obj = Paginator(stocks.order_by(*order, "overall_rank", "name"), STOCKS_PER_PAGE).get_page(request.GET.get("page"))
    rows = list(page_obj.object_list)
    _add_grade_buttons(rows)
    base = filters["base_query"]

    def link(sorts):
        by = ",".join(f"{c}.{w}" for c, w in sorts)
        return "?" + "&".join(filter(None, [base, f"by={by}" if by else ""]))

    current = link(chain)[1:]
    filters["hidden"] = [("by", ",".join(f"{c}.{w}" for c, w in chain))] if chain else []
    next_url = "?" + "&".join(filter(None, [current, f"page={page_obj.next_page_number()}&rows=1"])) if page_obj.has_next() else ""
    if request.GET.get("rows"):
        # Just the next rows, for the list's infinite scroll.
        return render(request, "partials/ranking_rows.html", {"stocks": rows, "next_url": next_url})
    shown = chain or [("rank", "asc")]
    spots = {c: (i + 1, w) for i, (c, w) in enumerate(shown)}
    headers = []
    for column, (label, _, first, title, css) in RANKING_COLUMNS.items():
        spot, way = spots.get(column, (None, None))
        headers.append({"label": label, "title": title, "css": css, "active": spot is not None, "up": way == "asc",
                        "spot": spot if len(shown) > 1 else None, "href": link([("rank", "desc")] if not chain and column == "rank" else tapped(chain, column))})
    context = {"stocks": rows, "filters": filters, "headers": headers, "next_url": next_url, "total": page_obj.paginator.count,
               "reset": link([]) if chain else ""}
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
# Preset size filter: on a tiny company a few small funds make a huge percentage change.
FLOW_DEFAULT_SIZE = "over2b"


@cached_page
def fund_flows(request):
    """Stocks institutions (funds, pensions, banks) put the most money into, or pulled
    the most out of, last quarter (from their 13F filings, via finviz), with the daily
    accumulation grade from price and volume (see accumulation.py)."""
    side = next((s for s in FLOW_SIDES if s[0] == request.GET.get("side")), FLOW_SIDES[0])
    sort = next((s for s in FLOW_SORTS if s[0] == request.GET.get("sort")), FLOW_SORTS[0])
    stocks = StockSummary.objects.filter(**{side[2]: 0})
    stocks, filters = _filtered(request, stocks, default_size=FLOW_DEFAULT_SIZE)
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
        "tab_groups": [
            _tabs(base, {"sort": sort[0]} if sort[0] != "flow" else {}, "side", [(v, label) for v, label, _ in FLOW_SIDES], side[0], "buying"),
            _tabs(base, {"side": side[0]} if side[0] != "buying" else {}, "sort", [(v, label) for v, label, _, _ in FLOW_SORTS], sort[0], "flow"),
        ],
    }
    return render(request, "fund_flows.html", context)


# The few reports that move the whole market. Everything else finviz rates high is
# medium, and what it rates medium is low (its low ones aren't shown).
HIGH_IMPACT = (
    "fed interest rate decision",
    "non farm payrolls",
    "inflation rate",  # CPI, and core CPI ("Core Inflation Rate")
    "core pce price index",
    "gdp growth rate",
)


# Reports where a lower number than expected is the good news (prices, unemployment, claims).
LOWER_IS_BETTER = ("inflation", "cpi", "ppi", "pce price", "price index", "unemployment", "jobless", "claims")
# Reports where a higher number is good news. Anything else (rate decisions, trade balance) is left uncolored.
HIGHER_IS_BETTER = (
    "gdp", "payroll", "retail sales", "ism", "pmi", "confidence", "sentiment", "housing starts",
    "building permits", "home sales", "durable goods", "industrial production", "factory orders",
    "jolts", "job openings", "adp", "personal income", "personal spending", "employment change",
)


def _number(text):
    match = re.search(r"-?\d+(?:\.\d+)?", str(text or "").replace(",", ""))
    return float(match.group(0)) if match else None


def clock_time(hhmm, day):
    """'08:30' -> '8:30 AM'; '' -> ''."""
    try:
        hour, minute = (int(part) for part in str(hhmm).split(":")[:2])
    except (TypeError, ValueError):
        return ""
    return f"{(hour - 1) % 12 + 1}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def new_york_zone(day):
    """'EST' in winter, 'EDT' in summer."""
    from zoneinfo import ZoneInfo

    return datetime(day.year, day.month, day.day, 12, tzinfo=ZoneInfo("America/New_York")).tzname()


def surprise(event):
    """"good" or "bad" if a released report beat or missed the forecast (from the
    economy's point of view), "" if it matched, isn't out yet or has no clear direction."""
    actual, forecast = _number(event.get("actual")), _number(event.get("forecast"))
    if actual is None or forecast is None or actual == forecast:
        return ""
    name = (event.get("event") or "").lower()
    if any(key in name for key in LOWER_IS_BETTER):
        better = actual < forecast
    elif any(key in name for key in HIGHER_IS_BETTER):
        better = actual > forecast
    else:
        return ""
    return "good" if better else "bad"


def impact_tier(event):
    """3 (high), 2 (medium), 1 (low) or 0 (not shown) for a calendar event."""
    importance = event.get("importance", 1)
    name = (event.get("event") or "").lower()
    if importance >= 3 and any(name.startswith(key) or name.startswith("core " + key) for key in HIGH_IMPACT):
        return 3
    return {3: 2, 2: 1}.get(importance, 0)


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
        tier = impact_tier(event)
        if not tier or event["date"] < (week_start - timedelta(days=7)).isoformat():
            continue
        days.setdefault(event["date"], []).append({**event, "tier": tier})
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
            # Only the reports that move markets: medium and high this week and next,
            # just the high ones for last week and two weeks out.
            events = [e for e in events if e["tier"] >= (3 if offset in (-1, 2) else 2)]
            for event in events:
                event["surprise"] = surprise(event)
                event["time_label"] = clock_time(event.get("time"), day)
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
        "time_zone": new_york_zone(on),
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


def search_matches(text, limit=8):
    """Stocks whose ticker starts with, or whose company name contains, the text:
    exact ticker first, then ticker starts, then name starts, then the rest; bigger companies first."""
    text = text.strip()
    if not text:
        return []
    upper, lower = text.upper(), text.lower()
    rows = StockSummary.objects.filter(Q(name__istartswith=text) | Q(company_name__icontains=text))
    rows = rows.values_list("name", "company_name", "mkt_cap")[:400]

    def order(row):
        name, company, cap = row
        company = (company or "").lower()
        if name == upper:
            tier = 0
        elif name.startswith(upper):
            tier = 1
        elif company.startswith(lower):
            tier = 2
        elif any(word.startswith(lower) for word in company.split()):
            tier = 3
        else:
            tier = 4
        return (tier, -(cap or 0), name)

    return [{"ticker": name, "company": company} for name, company, _ in sorted(rows, key=order)[:limit]]


def stock_search(request):
    """Suggestions for the search box as JSON, shown while typing."""
    text = request.GET.get("q", "")[:40]
    response = JsonResponse({"results": search_matches(text)})
    response["Cache-Control"] = "public, max-age=600"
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
    ("over2b", "Over $2B", 2e9, None),
    ("mega", "Mega (over $200B)", 200e9, None),
    ("large", "Large ($10B to $200B)", 10e9, 200e9),
    ("mid", "Mid ($2B to $10B)", 2e9, 10e9),
    ("small", "Small ($300M to $2B)", 300e6, 2e9),
    ("micro", "Micro (under $300M)", None, 300e6),
)
SHORT_FLOAT_MINIMUMS = ("5", "10", "20", "30")


def sparkline(closes, width=84, height=26):
    """A tiny line chart of closing prices as inline SVG: green if up over the span, red if down."""
    from django.utils.safestring import mark_safe

    closes = [c for c in closes or [] if isinstance(c, (int, float))]
    if len(closes) < 2:
        return ""
    low, high = min(closes), max(closes)
    span = (high - low) or 1
    step = width / (len(closes) - 1)
    points = " ".join(f"{i * step:.1f},{height - 2 - (c - low) / span * (height - 4):.1f}" for i, c in enumerate(closes))
    color = "#5cb85c" if closes[-1] >= closes[0] else "#d9534f"
    return mark_safe(
        f'<svg class="spark" width="{width}" height="{height}" viewBox="0 0 {width} {height}" aria-hidden="true">'
        f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/></svg>'
    )


def candles(bars, width=120, height=30):
    """A tiny candlestick chart as inline SVG, from [open, high, low, close] bars."""
    from django.utils.safestring import mark_safe

    bars = [b for b in bars or [] if isinstance(b, (list, tuple)) and len(b) == 4]
    if len(bars) < 2:
        return ""
    low, high = min(b[2] for b in bars), max(b[1] for b in bars)
    span = (high - low) or 1
    y = lambda v: height - 1 - (v - low) / span * (height - 2)
    slot = width / len(bars)
    body = max(1.0, slot * 0.62)
    parts = []
    for i, (o, h, l, c) in enumerate(bars):
        x = i * slot + slot / 2
        color = "#5cb85c" if c >= o else "#d9534f"
        top, bottom = y(max(o, c)), y(min(o, c))
        parts.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{y(h):.1f}" y2="{y(l):.1f}" stroke="{color}" stroke-width="0.8"/>'
                     f'<rect x="{x - body / 2:.1f}" y="{top:.1f}" width="{body:.1f}" height="{max(0.8, bottom - top):.1f}" fill="{color}"/>')
    return mark_safe(f'<svg class="spark" width="{width}" height="{height}" viewBox="0 0 {width} {height}" aria-hidden="true">{"".join(parts)}</svg>')


MOVER_SIDES = (("up", "+"), ("down", "\u2212"))
MOVER_UNITS = (("pct", "%"), ("usd", "$"))
MOVER_PERIODS = (("day", "1D"), ("week", "1W"), ("month", "1M"))
MOVERS_SHOWN = 50


def _choice(request, key, options):
    value = request.GET.get(key)
    return value if value in {v for v, _ in options} else options[0][0]


@cached_page
def movers(request):
    """The rated stocks that moved most over the last day, week or month."""
    side, unit, period = _choice(request, "side", MOVER_SIDES), _choice(request, "unit", MOVER_UNITS), _choice(request, "period", MOVER_PERIODS)
    summary = {
        name: (grade, company, cap)
        for name, grade, company, cap in StockSummary.objects.filter(overall_rank__isnull=False).values_list("name", "overall_grade", "company_name", "mkt_cap")
    }
    pct_field = f"{period}_pct"
    rows = []
    for row in (SiteFact.get("movers", {}) or {}).get("rows", []):
        pct = row.get(pct_field)
        if pct is None or row["name"] not in summary:
            continue
        grade, company, cap = summary[row["name"]]
        if unit == "usd":
            if not cap:
                continue
            # Market value gained or lost: today's value minus what it was then.
            change = cap * (1 - 1 / (1 + pct / 100))
        else:
            change = pct
        rows.append({**row, "grade_letter": grade, "company": company, "change": change})
    rows.sort(key=lambda r: r["change"], reverse=side == "up")
    rows = [r for r in rows if (r["change"] > 0 if side == "up" else r["change"] < 0)][:MOVERS_SHOWN]
    bars = ((SiteFact.get("mover_bars", {}) or {}).get(period)) or {}
    rank = {g: i for i, g in enumerate(GRADES)}
    for row in rows:
        change = row["change"]
        row["grade"] = grade_button(row["grade_letter"])
        row["grade_rank"] = rank.get(row["grade_letter"], len(GRADES))
        # Candles for the chosen period (as of the last close); the week's closes if missing.
        row["chart"] = candles(bars.get(row["name"])) or sparkline(row.get("spark"))
        row["change_text"] = f"{change:+.2f}%" if unit == "pct" else ("+" if change >= 0 else "-") + "$" + human_format(abs(change))
    keep = {"side": side, "unit": unit, "period": period}

    def tabs(param, options):
        links = []
        for value, label in options:
            query = {**keep, param: value}
            links.append({"label": label, "href": "?" + "&".join(f"{k}={v}" for k, v in query.items()), "active": value == keep[param]})
        return links

    context = {
        "rows": rows,
        "unit": unit,
        "side": side,
        "chart_title": {"day": "Past day", "week": "Past week", "month": "Past month"}[period],
        "one_line": True,
        "tab_groups": [tabs("side", MOVER_SIDES), tabs("period", MOVER_PERIODS), tabs("unit", MOVER_UNITS)],
    }
    return render(request, "movers.html", context)


SPOTLIGHT_SIDES = (("loved", "getting love"), ("hated", "getting hate"))


def love_scores(brief):
    """How loved or hated each Spotlight stock is, 0 (most hated) to 1 (most loved),
    relative to the rest of this week's list. Strength of the news (the AI's 1-10) times
    how much it was in the news (headline count, tempered), negative on the hate side."""
    raw = {}
    for side, sign in (("loved", 1), ("hated", -1)):
        for pick in brief.get(side) or []:
            if isinstance(pick, dict) and pick.get("ticker"):
                raw[pick["ticker"]] = sign * (pick.get("strength") or 5) * (1 + math.log2(max(1, pick.get("buzz") or 1)))
    if not raw:
        return {}
    low, high = min(raw.values()), max(raw.values())
    if high == low:
        return {t: 0.5 for t in raw}
    return {t: 0.04 + 0.96 * (v - low) / (high - low) for t, v in raw.items()}


HEART = "M12 21s-7.5-4.6-9.6-9.2C.9 8.4 3 4.5 6.7 4.5c2.2 0 3.6 1.3 5.3 3.3 1.7-2 3.1-3.3 5.3-3.3 3.7 0 5.8 3.9 4.3 7.3C19.5 16.4 12 21 12 21z"
# Skull (round head, jaw) over crossed bones; eyes and nose are cut out.
SKULL = ("M12 2.5c-4.1 0-7 2.9-7 6.6 0 2.2 1 3.8 2.5 4.8v2.3h9v-2.3c1.5-1 2.5-2.6 2.5-4.8 0-3.7-2.9-6.6-7-6.6z"
         "M3.2 17.2l1.2-1.3 15.4 5.2-.9 1.5zM20.8 17.2l-1.2-1.3-15.4 5.2.9 1.5z")
SKULL_HOLES = '<circle cx="9.2" cy="9.6" r="1.7"/><circle cx="14.8" cy="9.6" r="1.7"/><path d="M12 11.6l-1 2h2z"/>'


def heart(fill, key, skull=False):
    """A heart (or, for the hate side, a skull and crossbones) filled from the bottom up
    to `fill` (0-1)."""
    from django.utils.safestring import mark_safe

    color = "#e8508a" if not skull else "#e0605c"
    path, top_y, bottom_y = (SKULL, 2.5, 22.6) if skull else (HEART, 4.5, 21)
    top = bottom_y - (bottom_y - top_y) * fill
    holes = f'<g fill="#1f2d35">{SKULL_HOLES}</g>' if skull else ""
    label = f"{round(fill * 100)}% {'hate' if skull else 'love'}"
    return mark_safe(
        f'<svg class="love-heart" width="20" height="20" viewBox="0 0 24 24" role="img" aria-label="{label}">'
        f'<clipPath id="h-{key}"><rect x="0" y="{top:.1f}" width="24" height="24"/></clipPath>'
        f'<path d="{path}" fill="{color}" clip-path="url(#h-{key})"/>'
        f'<path d="{path}" fill="none" stroke="{color}" stroke-width="1.2" stroke-linejoin="round"/>{holes}</svg>'
    )


@cached_page
def spotlight(request):
    """The stocks in the news this week for good reasons or bad, picked with the market brief."""
    side = _choice(request, "side", SPOTLIGHT_SIDES)
    brief = SiteFact.get("market_brief", {}) or {}
    picks = [dict(p) for p in brief.get(side) or [] if isinstance(p, dict) and p.get("ticker")]
    tickers = [p["ticker"] for p in picks]
    grades = dict(StockSummary.objects.filter(name__in=tickers).values_list("name", "overall_grade"))
    closes = {}
    for name, prices in StockInfo.objects.filter(name__in=tickers).values_list("name", "prices"):
        if isinstance(prices, str):
            try:
                prices = json.loads(prices)
            except ValueError:
                prices = []
        closes[name] = [p for p in prices or [] if isinstance(p, (int, float)) and not math.isnan(p)][-6:]
    bars = SiteFact.get("spotlight_bars", {}) or {}
    love = love_scores(brief)
    hated = side == "hated"
    picks.sort(key=lambda p: love.get(p["ticker"], 0.5), reverse=not hated)
    news = {}
    for name, company, saved in StockInfo.objects.filter(name__in=tickers).values_list("name", "company_name", "stock_news"):
        news[name] = (company, recent_news(saved or [], days=7, ticker=name, company=company)[:3])
    rank = {g: i for i, g in enumerate(GRADES)}
    for pick in picks:
        pick["love"] = love.get(pick["ticker"], 0.5)
        # The hate side shows how hated: the most hated is the fullest skull.
        pick["score"] = 1 - pick["love"] if hated else pick["love"]
        pick["heart"] = heart(pick["score"], pick["ticker"], skull=hated)
        letter = grades.get(pick["ticker"], NO_GRADE)
        pick["grade_rank"] = rank.get(letter, len(GRADES))
        pick["company"], pick["news"] = news.get(pick["ticker"], (pick.get("company", ""), []))
        pick["grade"] = grade_button(grades.get(pick["ticker"], NO_GRADE))
        pick["chart"] = candles(bars.get(pick["ticker"])) or sparkline(closes.get(pick["ticker"]))
        week = closes.get(pick["ticker"]) or []
        pick["change"] = (week[-1] / week[0] - 1) * 100 if len(week) == 6 and week[0] else None
    context = {
        "picks": picks,
        "hated": side == "hated",
        "brief_date": date.fromisoformat(brief["date"]) if brief.get("date") else None,
        "tab_groups": [[{"label": label, "href": f"?side={value}" if value != "loved" else "?", "active": value == side} for value, label in SPOTLIGHT_SIDES]],
    }
    return render(request, "spotlight.html", context)


@cached_page
def leaders(request):
    """The best (or worst) rated stock in every sector, and in every industry inside it."""
    side = _choice(request, "side", (("top", "top"), ("bottom", "bottom")))
    rows = list(
        StockSummary.objects.filter(overall_rank__isnull=False, industry_rank__isnull=False)
        .exclude(industry="")
        .values("name", "sector", "industry", "overall_grade", "overall_rank", "industry_rank", "industry_count")
    )
    worst = side == "bottom"

    def pick(group, rank):
        chosen = None
        for row in group:
            if chosen is None or (row[rank] > chosen[rank] if worst else row[rank] < chosen[rank]):
                chosen = row
        return chosen

    order = {g: i for i, g in enumerate(GRADES)}

    def entry(name, row, extra=None):
        return {"name": name, "ticker": row["name"], "grade": grade_button(row["overall_grade"]),
                "grade_rank": order.get(row["overall_grade"], len(GRADES)), **(extra or {})}

    by_industry, by_sector = {}, {}
    for row in rows:
        by_industry.setdefault(row["industry"], []).append(row)
        by_sector.setdefault(row["sector"] or "other", []).append(row)
    industries = {}
    for industry, group in by_industry.items():
        best = pick(group, "industry_rank")
        industries[industry] = entry(industry, best, {"count": best["industry_count"], "sector": best["sector"] or "other"})
    sectors = []
    for sector, group in sorted(by_sector.items()):
        inside = sorted((i for i in industries.values() if i["sector"] == sector), key=lambda i: i["name"])
        sectors.append(entry(sector, pick(group, "overall_rank"), {"industries": inside}))
    flat = sorted(industries.values(), key=lambda i: i["name"])
    tabs = [[{"label": label, "href": "?" if value == "top" else f"?side={value}", "active": value == side} for value, label in (("top", "top"), ("bottom", "bottom"))]]
    return render(request, "leaders.html", {"sectors": sectors, "industries": flat, "side": side, "tab_groups": tabs})


GAMES = (
    {"slug": "word", "url": "word", "name": "word", "blurb": "guess the market word in 6 tries"},
    {"slug": "connections", "url": "categories", "name": "categories", "blurb": "find the 4 hidden groups of 4"},
    {"slug": "trivia", "url": "trivia", "name": "trivia", "blurb": "10 timed questions on the latest market news"},
    {"slug": "candle", "url": "candle", "name": "candle", "blurb": "tap to keep the price flying, don't get delisted"},
    {"slug": "bullrun", "url": "bullrun", "name": "bull run", "blurb": "outrun the bear, dodge the posts, grab green candles"},
    {"slug": "bearmarket", "url": "bearmarket", "name": "bear market", "blurb": "5 minute team deathmatch against the bears on wall street"},
)


def day_label(day):
    """date(2027, 1, 1) -> 'jan 1st 2027'."""
    suffix = "th" if 11 <= day.day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day.day % 10, "th")
    return f"{day:%b} {day.day}{suffix} {day.year}".lower()


def _game_page(request, name, template):
    """A daily AI-made game: the newest saved puzzle, numbered by its date."""
    from .pipeline.daily_games import latest

    puzzle = latest(name)
    context = {"puzzle": puzzle, "day": day_label(date.fromisoformat(puzzle["date"])) if puzzle else None}
    return render(request, template, context)


def connections_game(request):
    return _game_page(request, "connections", "connections.html")


def trivia_game(request):
    return _game_page(request, "trivia", "trivia.html")


def games(request):
    return render(request, "games.html", {"games": GAMES})


def bullrun_game(request):
    """An endless runner: a bull running from a bear down wall street."""
    return render(request, "bullrun.html")


def bearmarket_game(request):
    """A first-person team deathmatch: bulls against bears on wall street."""
    return render(request, "bearmarket.html")


def candle_game(request):
    """An arcade game: keep the candle on the chart and out of the holes."""
    return render(request, "candle.html")


def word_game(request):
    """The daily market word (same for everyone, new at midnight New York time)."""
    import base64

    from .games import puzzle_number, word_for

    on = market_today()
    answer = word_for(on)
    context = {
        "number": puzzle_number(on),
        "day": day_label(on),
        # Lightly hidden so a glance at the page source doesn't spoil it.
        "code": base64.b64encode(answer[::-1].encode()).decode(),
    }
    return render(request, "word.html", context)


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
            for field in ("overall_grade", "quality_grade", "performance_grade", "valuation_grade", "ai_grade", "accumulation_grade")
        }


def grades_at_least(grade):
    """The grades from A+ down to `grade` ([] if it isn't a grade)."""
    return list(GRADES[: GRADES.index(grade) + 1]) if grade in GRADES else []


def _filtered(request, stocks, short_float=False, default_size=None):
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
    # A page can preset a size (shown as a chosen filter); "any" turns it off.
    size = next((s for s in SIZES if s[0] == (query.get("size") or default_size)), None)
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
        # Open the filter box only for filters the visitor picked, not a page's preset.
        "open": any(key in query for key in chosen),
        "industries": list(
            StockSummary.objects.exclude(industry="").order_by("industry").values_list("industry", flat=True).distinct()
        ),
        "grades": GRADES,
        "grade_params": (("overall", "Rating"), ("perf", "Performance"), ("val", "Valuation"), ("ai", "AI grade")),
        "sizes": [(value, label) for value, label, _, _ in SIZES],
        "short_minimums": SHORT_FLOAT_MINIMUMS if short_float else (),
        # The current filters as a query string, for the page links.
        "query": "&".join(
            [f"{key}={quote(value)}" for key, value in chosen.items()]
            + (["size=any"] if default_size and query.get("size") == "any" else [])  # keep "any" across pages
        ),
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
        "description": analysis.get("description", ""),
        "swot": swot,
        "catalysts": _as_list(analysis.get("catalysts")),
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
