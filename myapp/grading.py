"""
The Analynix grading scheme.

Every stock gets a letter grade (A+ down to F-) for the twelve METRICS below,
plus an overall grade. Grades are relative: a stock is compared with similar
companies, not judged against fixed thresholds.

Periods: TTM = the trailing twelve months, Fwd = analysts' consensus for the
next fiscal year, MRQ = the most recent quarter's balance sheet.

Metric grades
-------------
1. Peers: the other stocks in the same industry. When fewer than MIN_PEERS
   stocks in the industry have a number for the metric, the stock is compared
   with its whole sector instead (or with every stock, if the sector is also
   too small).
2. Percentile: the share of those peers the stock beats, with ties counted as
   half, so 50 means exactly in the middle. For P/E, forward P/E, PEG, P/S and P/B
   lower is better, so "beating" a peer means being cheaper than it.
3. Letter: the percentile becomes a letter through GRADE_CUTOFFS, a bell curve
   centred on C: about 3% of stocks get an A+, 14% a C and 3% an F-.

A missing number is left out (the grade shows "N/A"); it is not treated as zero
or as an F-. The valuation ratios are only graded when positive: a company that
is losing money has no meaningful P/E, so its P/E grade is N/A (the losses already
count through earnings, profit margin and EPS), and the same goes for P/B when
book value is negative (often just the result of large buybacks).

Overall grade
-------------
A stock's percentiles for the four QUALITY_METRICS are averaged (WEIGHTS; the
performance and valuation metrics and the AI grade are shown but don't count, because
the back-test found they didn't predict returns). That average is ranked against every
other stock, which gives the overall score (0-100: the share of all stocks it
beats) and, through the same cutoffs, the overall letter grade. A stock needs at
least MIN_METRICS graded metrics to get an overall grade.

Performance and valuation grades
--------------------------------
The same as the overall grade, but averaging only the metrics in that group of
CATEGORIES (at least MIN_CATEGORY_METRICS of them) and without the AI grade.

Ranks
-----
Each rated stock's place by overall score: among all rated stocks, and among the
rated stocks in its industry (1 = best).

This module has no Django imports, so it can be tested on its own.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import median

GRADES = ("A+", "A", "A-", "B+", "B", "B-", "C+", "C", "C-", "D+", "D", "D-", "F+", "F", "F-")
NO_GRADE = "N/A"

# (lowest percentile that earns the grade, grade), best first. The bands form a
# symmetric bell curve around the middle (C = 43-57), so an average stock gets a C.
GRADE_CUTOFFS = (
    (97.0, "A+"),  # top 3%
    (94.0, "A"),
    (90.0, "A-"),
    (84.0, "B+"),
    (76.0, "B"),
    (67.0, "B-"),
    (57.0, "C+"),
    (43.0, "C"),  # middle 14%
    (33.0, "C-"),
    (24.0, "D+"),
    (16.0, "D"),
    (10.0, "D-"),
    (6.0, "F+"),
    (3.0, "F"),
    (0.0, "F-"),  # bottom 3%
)

# "Top Rated" page: B or better (top ~24%). "Low Rated" page: D or worse (bottom ~24%).
TOP_GRADES = GRADES[: GRADES.index("B") + 1]
LOW_GRADES = GRADES[GRADES.index("D") :]

# An industry needs this many stocks with a number for a metric to be the peer
# group for it; smaller industries are compared within their sector.
MIN_PEERS = 10

# A stock needs at least this many weighted measures to get an overall grade.
MIN_METRICS = 4


@dataclass(frozen=True)
class Metric:
    key: str  # key in StockData.values
    grade_field: str  # StockInfo field that stores the letter grade
    label: str
    higher_is_better: bool
    peers: str = "industry"  # "industry" (falling back to sector, then market) or "market"


METRICS = (
    Metric("revenue", "grade", "Revenue (TTM)", True),
    Metric("rev_growth", "rev_growth_grade", "Revenue growth (TTM)", True),
    Metric("ebitda_growth", "ebitda_growth_grade", "EBITDA growth (last year)", True),
    Metric("eps_growth_fwd", "eps_growth_fwd_grade", "EPS growth (Fwd)", True),
    Metric("profit", "profit_grade", "Earnings (TTM)", True),
    Metric("profit_margin", "profit_margin_grade", "Profit margin (TTM)", True),
    Metric("pe", "pe_grade", "P/E (TTM)", False),
    Metric("fwdpe", "fwdpe_grade", "P/E (Fwd)", False),
    Metric("peg", "peg_grade", "PEG (Fwd)", False),
    Metric("eps", "eps_grade", "EPS (TTM)", True),
    Metric("ps", "ps_grade", "P/S (TTM)", False),
    Metric("pb", "pb_grade", "P/B (MRQ)", False),
)

# The quality measures the overall grade is built from. The back-test (Dec 2026,
# pipeline/grade_experiments.py) found these predicted returns; the twelve above did
# not. Their grades are stored in StockInfo.quality (grade_field is the key there).
QUALITY_METRICS = (
    Metric("gross_profitability", "gross_profitability", "Gross profit / assets", True),
    Metric("roe", "roe", "Return on equity", True),
    Metric("share_change", "share_change", "Change in share count (1 yr)", False, "market"),
    Metric("asset_growth", "asset_growth", "Asset growth (1 yr)", False, "market"),
)

# The groups the stock page shows the metrics in, each with its own grade.
CATEGORIES = {
    "performance": ("revenue", "rev_growth", "ebitda_growth", "eps_growth_fwd", "profit", "profit_margin"),
    "valuation": ("pe", "fwdpe", "peg", "eps", "ps", "pb"),
    "quality": tuple(m.key for m in QUALITY_METRICS),
}
MIN_CATEGORY_METRICS = 2

# Momentum: the stock's return over the past year, leaving out the latest month
# (short-term moves tend to reverse). Ranked against every stock.
MOMENTUM = Metric("momentum", "momentum", "Stock return, past year", True, "market")

# How much each measure counts toward the overall grade. Tested in the back-test
# (Dec 2026): half the classic performance/valuation metrics, the quality measures and
# momentum. The others (EBITDA growth, forecasts, PEG) are shown but don't count: there's
# no record of their past values to test them on.
CLASSIC_WEIGHTED = ("revenue", "rev_growth", "profit", "profit_margin", "eps", "pe", "ps", "pb")
WEIGHTS = {
    **{key: 0.5 / len(CLASSIC_WEIGHTED) for key in CLASSIC_WEIGHTED},
    **{metric.key: 1.0 / len(QUALITY_METRICS) for metric in QUALITY_METRICS},
    MOMENTUM.key: 0.5,
}

# Extreme values are capped before ranking: past these they're almost always odd data
# (a reverse split read as a 90% buyback, a company winding down read as careful with
# its assets, gross profit thousands of times a shell company's assets), and they put
# tiny, struggling companies at the top.
CLIPS = {
    "gross_profitability": (None, 2.0),
    "roe": (-1.0, 1.0),
    "share_change": (-0.10, 1.0),
    "asset_growth": (-0.10, 2.0),
    "momentum": (-0.9, 3.0),
}

# A stock needs at least this many of the four quality measures, and a market value
# of at least MIN_RATED_CAP, for an overall grade (the back-test only covers those).
MIN_QUALITY = 3
MIN_RATED_CAP = 300e6

# The AI analyst's grade is shown but doesn't count: the back-test can't check it.
AI_WEIGHT = 0.0


def _band_midpoints():
    midpoints, upper = {}, 100.0
    for lower, grade in GRADE_CUTOFFS:
        midpoints[grade] = (lower + upper) / 2
        upper = lower
    return midpoints


# A letter grade from the AI analyst counts as the percentile in the middle of
# its band, e.g. B+ (84-90) counts as 87.
GRADE_MIDPOINTS = _band_midpoints()


def letter_grade(percentile):
    """Letter grade for a percentile (0-100); "N/A" when there is none."""
    if percentile is None:
        return NO_GRADE
    for lower, grade in GRADE_CUTOFFS:
        if percentile >= lower:
            return grade
    return GRADES[-1]


def percentile_ranks(values, higher_is_better=True):
    """Map each key to the share (0-100) of the group it beats; ties count half.

    A group of one scores 50.
    """
    scores = {key: value if higher_is_better else -value for key, value in values.items()}
    ordered = sorted(scores.values())
    count = len(ordered)
    ranks = {}
    for key, score in scores.items():
        below = bisect_left(ordered, score)
        ties = bisect_right(ordered, score) - below  # includes the stock itself
        ranks[key] = 100.0 * (below + 0.5 * ties) / count
    return ranks


@dataclass
class StockData:
    """What the grader needs to know about one stock."""

    name: str
    industry: str
    sector: str
    values: dict  # metric key -> number, or None when missing
    ai_grade: str | None = None


@dataclass
class StockResult:
    grades: dict  # StockInfo grade field -> letter grade
    percentiles: dict  # metric key -> percentile (only graded metrics)
    peer_groups: dict  # metric key -> "industry", "sector" or "market"
    peer_medians: dict  # metric key -> median of that peer group (None if it has none)
    composite: float | None  # weighted average of percentiles
    overall_score: float | None  # share of all stocks this one beats (0-100)
    overall_grade: str = NO_GRADE
    ai_grade_used: bool = field(default=False)
    category_grades: dict = field(default_factory=dict)  # "performance"/"valuation" -> letter grade
    overall_rank: int | None = None  # 1 = best of all rated stocks
    rated_count: int = 0  # how many stocks have an overall grade
    industry_rank: int | None = None  # 1 = best rated stock in its industry
    industry_count: int = 0  # rated stocks in its industry
    quality_grades: dict = field(default_factory=dict)  # quality metric key -> letter grade


def _clipped(key, value):
    if value is None or key not in CLIPS:
        return value
    low, high = CLIPS[key]
    if low is not None:
        value = max(low, value)
    if high is not None:
        value = min(high, value)
    return value


def grade_stocks(stocks, weights=None):
    """Grade every stock. Returns {ticker: StockResult}. `weights` (default WEIGHTS)
    lets the back-test try other mixes."""
    weights = WEIGHTS if weights is None else weights
    percentiles = {stock.name: {} for stock in stocks}
    peer_groups = {stock.name: {} for stock in stocks}
    peer_medians = {stock.name: {} for stock in stocks}

    for metric in METRICS + QUALITY_METRICS + (MOMENTUM,):
        graded = [s for s in stocks if s.values.get(metric.key) is not None]
        by_industry, by_sector = defaultdict(list), defaultdict(list)
        for stock in graded:
            by_industry[stock.industry].append(stock)
            by_sector[stock.sector].append(stock)

        ranks, medians = {}, {}
        for stock in stocks:
            # The peer group depends only on the stock's industry and sector, so
            # stocks without this number still get one (for the median shown).
            if metric.peers == "market":
                level, label, members = "market", None, graded
            elif len(by_industry[stock.industry]) >= MIN_PEERS:
                level, label, members = "industry", stock.industry, by_industry[stock.industry]
            elif len(by_sector[stock.sector]) >= MIN_PEERS:
                level, label, members = "sector", stock.sector, by_sector[stock.sector]
            else:
                level, label, members = "market", None, graded
            if (level, label) not in ranks:
                values = {m.name: _clipped(metric.key, m.values[metric.key]) for m in members}
                ranks[level, label] = percentile_ranks(values, metric.higher_is_better)
                medians[level, label] = median(values.values()) if values else None
            peer_groups[stock.name][metric.key] = level
            peer_medians[stock.name][metric.key] = medians[level, label]
            if stock.name in ranks[level, label]:
                percentiles[stock.name][metric.key] = ranks[level, label][stock.name]

    composites, used_ai = {}, set()
    for stock in stocks:
        weighted = [(weights.get(k, 0.0), p) for k, p in percentiles[stock.name].items()]
        weighted = [(w, p) for w, p in weighted if w > 0]
        if len(weighted) < MIN_METRICS:
            continue
        if sum(1 for m in QUALITY_METRICS if m.key in percentiles[stock.name]) < MIN_QUALITY:
            continue
        cap = stock.values.get("mkt_cap")
        if cap is not None and cap < MIN_RATED_CAP:
            continue
        if AI_WEIGHT > 0 and stock.ai_grade in GRADE_MIDPOINTS:
            weighted.append((AI_WEIGHT, GRADE_MIDPOINTS[stock.ai_grade]))
            used_ai.add(stock.name)
        total_weight = sum(w for w, _ in weighted)
        composites[stock.name] = sum(w * p for w, p in weighted) / total_weight

    overall = percentile_ranks(composites) if composites else {}

    category_scores = {}
    for category, keys in CATEGORIES.items():
        averages = {}
        for stock in stocks:
            values = [percentiles[stock.name][k] for k in keys if k in percentiles[stock.name]]
            if len(values) >= MIN_CATEGORY_METRICS:
                averages[stock.name] = sum(values) / len(values)
        category_scores[category] = percentile_ranks(averages) if averages else {}

    overall_ranks = rank_positions(composites)
    industry_of = {stock.name: stock.industry for stock in stocks}
    by_industry = defaultdict(dict)
    for name, composite in composites.items():
        by_industry[industry_of[name]][name] = composite
    industry_ranks = {}
    for members in by_industry.values():
        industry_ranks.update(rank_positions(members))

    results = {}
    for stock in stocks:
        stock_percentiles = percentiles[stock.name]
        score = overall.get(stock.name)
        results[stock.name] = StockResult(
            grades={m.grade_field: letter_grade(stock_percentiles.get(m.key)) for m in METRICS},
            quality_grades={m.key: letter_grade(stock_percentiles.get(m.key)) for m in QUALITY_METRICS + (MOMENTUM,)},
            percentiles=stock_percentiles,
            peer_groups=peer_groups[stock.name],
            peer_medians=peer_medians[stock.name],
            composite=composites.get(stock.name),
            overall_score=score,
            overall_grade=letter_grade(score),
            ai_grade_used=stock.name in used_ai,
            category_grades={
                category: letter_grade(scores.get(stock.name)) for category, scores in category_scores.items()
            },
            overall_rank=overall_ranks.get(stock.name),
            rated_count=len(composites),
            industry_rank=industry_ranks.get(stock.name),
            industry_count=len(by_industry.get(stock.industry, {})),
        )
    return results


def rank_positions(scores):
    """Map each key to its place when sorted by score, highest first (1 = best).

    Equal scores share a place, like sports standings (1, 2, 2, 4).
    """
    ordered = sorted(-score for score in scores.values())
    return {key: 1 + bisect_left(ordered, -score) for key, score in scores.items()}


# --- Reading the inputs from a StockInfo row --------------------------------


def _positive(value):
    return value if value is not None and value > 0 else None


def metric_values(stock):
    """The grading inputs for one StockInfo row (None means missing).

    Valuation ratios count only when positive (see the module docstring).
    """
    return {
        "revenue": stock.revenue,
        "rev_growth": stock.rev_growth_float,
        "ebitda_growth": stock.ebitda_growth_float,
        "eps_growth_fwd": stock.eps_growth_fwd_float,
        "profit": stock.profit,
        "profit_margin": stock.profit_margin_float,
        "pe": _positive(stock.pe_float),
        "fwdpe": _positive(stock.fwdpe_float),
        "peg": _positive(stock.peg_float),
        "eps": stock.eps_float,
        "ps": _positive(stock.ps_float),
        "pb": _positive(stock.pb_float),
    }


def current_ai_grade(analysis):
    """The AI analyst's grade, if it was produced by the current pipeline.

    Analyses from the old pipeline (no "as_of" date) are ignored: the old prompt
    fed the model the old, miscalculated metric grades, so its grade inherited
    those errors.
    """
    if not isinstance(analysis, dict) or not analysis.get("as_of"):
        return None
    grade = analysis.get("grade")
    return grade if grade in GRADES else None


# --- Quality measures from the yearly statements -----------------------------------

# A share count that changed by about one of these ratios in a year was most likely a
# stock split, which Yahoo's statements don't always adjust for: left out.
SPLIT_RATIOS = (2, 3, 4, 5, 8, 10, 15, 20, 25, 30, 40, 50, 100)


def _statement_row(financials, statement, label):
    table = (financials or {}).get(statement) or {}
    for row in table.get("rows") or []:
        if row.get("label") == label:
            return row.get("values") or []
    return []


def _last_two(values):
    """(latest, the year before) from a row's values (oldest first), skipping blanks at the end."""
    numbers = [v for v in values]
    while numbers and numbers[-1] is None:
        numbers.pop()
    if not numbers:
        return None, None
    return numbers[-1], numbers[-2] if len(numbers) >= 2 else None


def looks_like_split(ratio):
    for split in SPLIT_RATIOS:
        for target in (split, 1 / split):
            if abs(ratio / target - 1) < 0.03:
                return True
    return False


def quality_values(financials, roe_percent=None):
    """The quality measures for one stock from its yearly statements
    (CompanyReport.financials) and finviz's ROE (percent, TTM). None = missing."""
    gross, _ = _last_two(_statement_row(financials, "income", "Gross profit"))
    income, _ = _last_two(_statement_row(financials, "income", "Net income"))
    assets, assets_before = _last_two(_statement_row(financials, "balance", "Total assets"))
    equity, _ = _last_two(_statement_row(financials, "balance", "Shareholders' equity"))
    shares, shares_before = _last_two(_statement_row(financials, "balance", "Shares outstanding"))

    values = {"gross_profitability": None, "roe": None, "share_change": None, "asset_growth": None}
    if gross is not None and assets and assets > 0:
        values["gross_profitability"] = gross / assets
    if roe_percent is not None:
        values["roe"] = roe_percent / 100
    elif income is not None and equity and equity > 0:
        values["roe"] = income / equity
    if values["roe"] is not None and not (equity is None or equity > 0) and roe_percent is not None:
        values["roe"] = None  # negative equity makes ROE meaningless
    if assets and assets_before and assets_before > 0:
        values["asset_growth"] = assets / assets_before - 1
    if shares and shares_before and shares_before > 0:
        ratio = shares / shares_before
        if not looks_like_split(ratio):
            values["share_change"] = ratio - 1
    return values


def ebitda_growth_from(financials):
    """Growth of EBITDA in the latest fiscal year over the year before, from the yearly
    statements (CompanyReport.financials). None without both years or off a loss."""
    latest, before = _last_two(_statement_row(financials, "income", "EBITDA"))
    if latest is None or before is None or before <= 0:
        return None
    return latest / before - 1


def momentum_from_closes(closes):
    """The past year's return leaving out the latest month, from daily closes (oldest
    first): about 252 trading days back to 21 days back. None without a year of prices."""
    numbers = [c for c in closes or [] if isinstance(c, (int, float)) and c == c and c > 0]
    if len(numbers) < 253:
        return None
    return numbers[-22] / numbers[-253] - 1
