"""Recompute every stock's grades and industry comparisons, and save them."""

import json
import logging
from collections import Counter, defaultdict
from statistics import median  # for the industry's median market cap

from django.db import transaction

from myapp.grading import (
    GRADES,
    METRICS,
    NO_GRADE,
    MOMENTUM,
    QUALITY_METRICS,
    StockData,
    current_ai_grade,
    grade_stocks,
    ebitda_growth_from,
    momentum_from_closes,
    metric_values,
    quality_values,
)
from myapp.accumulation import accumulation_grades, institutional_flow
from myapp.models import CompanyReport, GroupStats, StockInfo, StockSummary
from myapp.stats import fact_number, group_medians

from .formatting import MISSING, human_format, percent

log = logging.getLogger(__name__)

SAVE_BATCH = 500

# Everything grading reads; skips the large price-history and news fields.
INPUT_FIELDS = (
    "name",
    "industry",
    "sector",
    "mkt_cap",
    "up_down_volume",
    "revenue",
    "rev_growth_float",
    "ebitda_growth",
    "ebitda_growth_float",
    "eps_growth_fwd_float",
    "profit",
    "profit_margin_float",
    "pe_float",
    "fwdpe_float",
    "peg_float",
    "eps_float",
    "ps_float",
    "pb_float",
    "bvps",
    "gpt_analysis",
    # Not graded; copied to the list table (StockSummary) or used for the industry medians.
    "company_name",
    "mkt_cap_short",
    "dtc",
    "short_float",
    "short_float_float",
    "key_facts",
    "quality",
)

OUTPUT_FIELDS = [m.grade_field for m in METRICS] + [
    "ebitda_growth",
    "ebitda_growth_float",
    "overall_grade",
    "overall_grade_num",
    "peer_groups",
    "avg_rev",
    "avg_rev_growth",
    "avg_ebitda_growth",
    "avg_eps_growth_fwd",
    "avg_profit",
    "avg_profit_margin",
    "avg_pe",
    "avg_fwdpe",
    "avg_peg",
    "avg_eps",
    "avg_ps",
    "avg_pb",
    "avg_mkt_cap",
    "ind_size",
    "mkt_share",
    "mkt_share_float",
    "performance_grade",
    "valuation_grade",
    "overall_rank",
    "rated_count",
    "industry_rank",
    "industry_count",
    "quality",
]


def _rounded4(number):
    return None if number is None else round(number, 4)


def _rounded(number):
    return None if number is None else round(number, 2)


def regrade_all():
    """Grade every stock in the database. Returns {grade: count} for the overall grades."""
    stocks = list(StockInfo.objects.only(*INPUT_FIELDS))
    statements = dict(CompanyReport.objects.values_list("name", "financials").iterator(chunk_size=500))
    momentum = {}
    for name, closes in StockInfo.objects.values_list("name", "prices").iterator(chunk_size=200):
        if isinstance(closes, str):
            try:
                closes = json.loads(closes)
            except ValueError:
                closes = []
        momentum[name] = momentum_from_closes(closes if isinstance(closes, list) else [])
    data = []
    quality_inputs = {}
    for stock in stocks:
        financials = statements.get(stock.name)
        if financials and (financials.get("income") or {}).get("rows"):
            growth = ebitda_growth_from(financials)
            stock.ebitda_growth_float = _rounded4(growth)
            stock.ebitda_growth = percent(growth)
        values = metric_values(stock)
        quality_inputs[stock.name] = quality_values(statements.get(stock.name), _fact(stock, "ROE"))
        values.update(quality_inputs[stock.name])
        values["momentum"] = momentum.get(stock.name)
        values["mkt_cap"] = stock.mkt_cap
        data.append(
            StockData(
                name=stock.name,
                industry=stock.industry,
                sector=stock.sector,
                values=values,
                ai_grade=current_ai_grade(stock.gpt_analysis),
            )
        )
    results = grade_stocks(data)

    caps = defaultdict(list)
    for stock in stocks:
        if stock.mkt_cap:
            caps[stock.industry].append(stock.mkt_cap)

    for stock in stocks:
        result = results[stock.name]
        for field, letter in result.grades.items():
            setattr(stock, field, letter)
        stock.overall_grade = result.overall_grade
        stock.overall_grade_num = round(result.overall_score, 1) if result.overall_score is not None else 0
        stock.performance_grade = result.category_grades.get("performance", NO_GRADE)
        stock.valuation_grade = result.category_grades.get("valuation", NO_GRADE)
        stock.overall_rank = result.overall_rank
        stock.rated_count = result.rated_count
        stock.industry_rank = result.industry_rank
        stock.industry_count = result.industry_count
        stock.peer_groups = result.peer_groups
        stock.quality = {
            "values": {k: _rounded4(v) for k, v in {**quality_inputs[stock.name], "momentum": momentum.get(stock.name)}.items()},
            "grades": result.quality_grades,
            "medians": {m.key: _rounded4(result.peer_medians.get(m.key)) for m in QUALITY_METRICS + (MOMENTUM,)},
            "grade": result.category_grades.get("quality", NO_GRADE),
        }
        # The median of the same peer group the grade compares against.
        peers = result.peer_medians
        stock.avg_rev = human_format(peers.get("revenue"))
        stock.avg_rev_growth = percent(peers.get("rev_growth"))
        stock.avg_ebitda_growth = percent(peers.get("ebitda_growth"))
        stock.avg_eps_growth_fwd = percent(peers.get("eps_growth_fwd"))
        stock.avg_profit = human_format(peers.get("profit"))
        stock.avg_profit_margin = percent(peers.get("profit_margin"))
        stock.avg_pe = _rounded(peers.get("pe"))
        stock.avg_fwdpe = _rounded(peers.get("fwdpe"))
        stock.avg_peg = _rounded(peers.get("peg"))
        stock.avg_eps = _rounded(peers.get("eps"))
        stock.avg_ps = _rounded(peers.get("ps"))
        stock.avg_pb = _rounded(peers.get("pb"))
        industry_caps = caps.get(stock.industry, [])
        industry_size = sum(industry_caps)
        stock.avg_mkt_cap = human_format(median(industry_caps)) if industry_caps else MISSING
        stock.ind_size = human_format(industry_size) if industry_caps else MISSING
        share = stock.mkt_cap / industry_size if stock.mkt_cap and industry_size else None
        stock.mkt_share_float = share
        stock.mkt_share = percent(share)

    # One short transaction per batch, so the site's own writes (live prices) never wait long.
    for start in range(0, len(stocks), SAVE_BATCH):
        with transaction.atomic():
            StockInfo.objects.bulk_update(stocks[start : start + SAVE_BATCH], OUTPUT_FIELDS)

    rebuild_summary(stocks)
    rebuild_group_stats(stocks)

    counts = Counter(result.overall_grade for result in results.values())
    used_ai = sum(result.ai_grade_used for result in results.values())
    log.info("Graded %d stocks (%d with an AI grade)", len(stocks), used_ai)
    return {grade: counts.get(grade, 0) for grade in (*GRADES, NO_GRADE)}


def _fact(stock, key):
    facts = stock.key_facts if isinstance(stock.key_facts, dict) else {}
    return fact_number(facts.get(key))


def rebuild_summary(stocks):
    """Replace the list table (StockSummary) with the freshly graded stocks."""
    accumulation = accumulation_grades({stock.name: stock.up_down_volume for stock in stocks})
    rows = [
        StockSummary(
            name=stock.name,
            company_name=stock.company_name,
            sector=stock.sector,
            industry=stock.industry,
            mkt_cap=stock.mkt_cap,
            mkt_cap_short=stock.mkt_cap_short if stock.mkt_cap_short not in ("", "default") else "N/A",
            overall_grade=stock.overall_grade,
            overall_score=stock.overall_grade_num,
            overall_rank=stock.overall_rank,
            industry_rank=stock.industry_rank,
            industry_count=stock.industry_count,
            performance_grade=stock.performance_grade,
            valuation_grade=stock.valuation_grade,
            quality_grade=(stock.quality or {}).get("grade", NO_GRADE) if isinstance(stock.quality, dict) else NO_GRADE,
            ai_grade=stock.ai_grade,
            dtc=stock.dtc,
            short_float=stock.short_float,
            short_float_float=stock.short_float_float,
            inst_own=_fact(stock, "Inst Own"),
            inst_trans=_fact(stock, "Inst Trans"),
            insider_trans=_fact(stock, "Insider Trans"),
            inst_flow=institutional_flow(stock.mkt_cap, _fact(stock, "Inst Own"), _fact(stock, "Inst Trans")),
            up_down_volume=stock.up_down_volume,
            accumulation_grade=accumulation[stock.name],
        )
        for stock in stocks
    ]
    with transaction.atomic():
        StockSummary.objects.all().delete()
        StockSummary.objects.bulk_create(rows, batch_size=SAVE_BATCH)


def rebuild_group_stats(stocks):
    """Industry and sector medians of the extra statistics (GroupStats)."""
    medians = group_medians((stock.industry, stock.sector, stock.key_facts) for stock in stocks)
    with transaction.atomic():
        GroupStats.objects.all().delete()
        GroupStats.objects.bulk_create(
            [GroupStats(key=key, medians=values, counts=counts) for key, (values, counts) in medians.items()],
            batch_size=SAVE_BATCH,
        )
