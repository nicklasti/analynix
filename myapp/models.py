"""Database models for Analynix."""

from django.db import models
from django.utils.html import format_html

from .grading import GRADES, METRICS, NO_GRADE, current_ai_grade

# Bootstrap button class per grade letter (D and F share the red style).
GRADE_BUTTON_CLASSES = {
    "A": "btn-success",
    "B": "btn-warning",
    "C": "btn-orange",
    "D": "btn-danger",
    "F": "btn-danger",
}


def grade_button(grade):
    """The coloured button the templates show for a letter grade."""
    if grade not in GRADES:
        return format_html('<button class="btn btn-secondary">{}</button>', NO_GRADE)
    return format_html('<button class="btn {}">{}</button>', GRADE_BUTTON_CLASSES[grade[0]], grade)


class StockInfo(models.Model):
    """One stock: fundamentals from finviz, price history, grades, news and AI analysis.

    Missing numbers are stored as NULL. The text fields next to the numbers hold
    the formatted values the site displays. The avg_* fields hold the *median* of
    the stock's peer group for that metric (see peer_groups); the names date from
    when they held industry averages.
    """

    # Identity
    name = models.TextField(default="default", primary_key=True)  # ticker
    company_name = models.TextField(default="default")
    sector = models.TextField(default="default")
    industry = models.TextField(default="default")

    # Price
    stock_price = models.FloatField(default=0)
    # When stock_price was last refreshed from a live quote (see pipeline/quotes.py).
    price_updated_at = models.DateTimeField(null=True, blank=True)
    prices = models.JSONField(default=dict)  # daily closes, same order as `dates`
    dates = models.JSONField(default=dict)
    # Volume on up days / volume on down days, last 13 weeks (see accumulation.py).
    up_down_volume = models.FloatField(null=True, blank=True)
    last_update = models.TextField(default="default")

    # Fundamentals: display text and numeric value
    beta = models.FloatField(null=True, blank=True)
    mkt_cap = models.FloatField(null=True, blank=True)
    mkt_cap_short = models.TextField(default="default")
    revenue = models.FloatField(null=True, blank=True)  # TTM
    revenue_short = models.TextField(default="default")
    rev_growth = models.TextField(default="default")
    rev_growth_float = models.FloatField(null=True, blank=True)  # TTM vs the previous 12 months
    ebitda_growth = models.TextField(default="N/A")
    ebitda_growth_float = models.FloatField(null=True, blank=True)  # TTM vs the previous 12 months
    ebitda_as_of = models.DateField(null=True, blank=True)  # when ebitda_growth was last fetched
    eps_growth_fwd = models.TextField(default="N/A")
    eps_growth_fwd_float = models.FloatField(null=True, blank=True)  # analysts' estimate, next year
    profit = models.FloatField(null=True, blank=True)
    profit_short = models.TextField(default="default")
    profit_margin = models.TextField(default="default")
    profit_margin_float = models.FloatField(null=True, blank=True)
    pe = models.TextField(default="default")
    pe_float = models.FloatField(null=True, blank=True)
    fwdpe = models.TextField(default="default")
    fwdpe_float = models.FloatField(null=True, blank=True)
    peg = models.TextField(default="N/A")
    peg_float = models.FloatField(null=True, blank=True)  # P/E / 5-year EPS growth estimate
    eps = models.TextField(default="default")
    eps_float = models.FloatField(null=True, blank=True)
    ps = models.TextField(default="default")
    ps_float = models.FloatField(null=True, blank=True)
    pb = models.TextField(default="default")
    pb_float = models.FloatField(null=True, blank=True)
    book_value = models.TextField(default=0)
    bvps = models.FloatField(null=True, blank=True)
    avg_volume = models.TextField(default="default")
    avg_volume_float = models.FloatField(default=0)
    shares_float = models.TextField(default="default")
    shares_float_float = models.FloatField(default=0)
    short_float = models.TextField(default="default")
    short_float_float = models.FloatField(default=0)
    dtc = models.FloatField(null=True, blank=True)  # days to cover (short ratio)

    # Industry comparisons (medians; see the class docstring)
    avg_rev = models.TextField(default="default")
    avg_rev_growth = models.TextField(default="default")
    avg_ebitda_growth = models.TextField(default="N/A")
    avg_eps_growth_fwd = models.TextField(default="N/A")
    avg_profit = models.TextField(default="default")
    avg_profit_margin = models.TextField(default="default")
    avg_pe = models.FloatField(null=True, blank=True)
    avg_fwdpe = models.FloatField(null=True, blank=True)
    avg_peg = models.FloatField(null=True, blank=True)
    avg_eps = models.FloatField(null=True, blank=True)
    avg_ps = models.FloatField(null=True, blank=True)
    avg_pb = models.FloatField(null=True, blank=True)
    avg_mkt_cap = models.TextField(default="default")
    ind_size = models.TextField(default="default")
    mkt_share = models.TextField(default="default")
    mkt_share_float = models.FloatField(null=True, blank=True)

    # Grades (see myapp/grading.py). `grade` is the revenue grade.
    grade = models.TextField(default="default")
    rev_growth_grade = models.TextField(default="default")
    ebitda_growth_grade = models.TextField(default="N/A")
    eps_growth_fwd_grade = models.TextField(default="N/A")
    profit_grade = models.TextField(default="default")
    profit_margin_grade = models.TextField(default="default")
    pe_grade = models.TextField(default="default")
    fwdpe_grade = models.TextField(default="default")
    peg_grade = models.TextField(default="N/A")
    eps_grade = models.TextField(default="default")
    ps_grade = models.TextField(default="default")
    pb_grade = models.TextField(default="default")
    overall_grade = models.TextField(default="default")
    overall_grade_num = models.FloatField(default=0)  # overall score: % of stocks it beats
    # Metric key -> "industry", "sector" or "market": the group each grade (and the
    # median shown next to it) compares against. Small industries use their sector.
    peer_groups = models.JSONField(default=dict, blank=True)

    # News headlines (a rolling week; see pipeline/news.py) and the AI analyst's write-up
    stock_news = models.JSONField(default=dict)
    # From the finviz quote page, for the AI analyst: what the company does, recent
    # analyst rating changes and a few more statistics.
    profile = models.TextField(default="", blank=True)
    analyst_ratings = models.JSONField(default=list, blank=True)
    key_facts = models.JSONField(default=dict, blank=True)
    gpt_analysis = models.JSONField(default=dict)

    # Group grades and ranks (see grading.py). Added in December 2026, after the big
    # fields above, so they're stored at the end of each row.
    performance_grade = models.TextField(default="N/A")
    valuation_grade = models.TextField(default="N/A")
    # The quality measures the overall grade is built from (grading.QUALITY_METRICS):
    # {"values": {key: number}, "grades": {key: letter}, "medians": {key: number},
    #  "grade": letter for the group}
    quality = models.JSONField(default=dict, blank=True)
    overall_rank = models.IntegerField(null=True, blank=True)  # 1 = best of all rated stocks
    rated_count = models.IntegerField(default=0)
    industry_rank = models.IntegerField(null=True, blank=True)  # 1 = best in its industry
    industry_count = models.IntegerField(default=0)

    class Meta:
        indexes = [
            models.Index(fields=["overall_grade", "overall_grade_num"]),
            # The short-squeeze list sorts by days to cover. Without an index SQLite reads
            # every row, price history included, which took ~30 s on the server.
            models.Index(fields=["-dtc", "name"], name="myapp_stockinfo_dtc_idx"),
        ]

    def __str__(self):
        return f"{self.name} ({self.company_name})"

    @property
    def ai_grade(self):
        """The AI analyst's grade as displayed (old analyses included)."""
        analysis = self.gpt_analysis if isinstance(self.gpt_analysis, dict) else {}
        grade = analysis.get("grade")
        return grade if grade in GRADES else NO_GRADE

    @property
    def ai_grade_counts(self):
        """Whether the AI grade is current enough to count toward the overall grade."""
        return current_ai_grade(self.gpt_analysis) is not None

    def colorized_grades(self):
        """Grade buttons for every grade, keyed like the templates expect."""
        grades = {m.grade_field: grade_button(getattr(self, m.grade_field)) for m in METRICS}
        grades["overall_grade"] = grade_button(self.overall_grade)
        grades["gpt_grade"] = grade_button(self.ai_grade)
        grades["performance_grade"] = grade_button(self.performance_grade)
        grades["valuation_grade"] = grade_button(self.valuation_grade)
        quality = self.quality if isinstance(self.quality, dict) else {}
        grades["quality_grade"] = grade_button(quality.get("grade", "N/A"))
        for key, letter in (quality.get("grades") or {}).items():
            grades[f"quality_{key}"] = grade_button(letter)
        return grades


class StockSummary(models.Model):
    """A small copy of each stock's list columns, rebuilt after every grading.

    The Top/Low Rated and short-squeeze lists (with their filters) and the
    comparable companies on a stock's page read this table. Reading the same
    columns from StockInfo is slow: its rows hold whole price histories.
    """

    name = models.TextField(primary_key=True)
    company_name = models.TextField(default="")
    sector = models.TextField(default="")
    industry = models.TextField(default="")
    mkt_cap = models.FloatField(null=True, blank=True)
    mkt_cap_short = models.TextField(default="N/A")
    overall_grade = models.TextField(default="N/A")
    overall_score = models.FloatField(default=0)
    overall_rank = models.IntegerField(null=True, blank=True)
    industry_rank = models.IntegerField(null=True, blank=True)
    industry_count = models.IntegerField(default=0)
    performance_grade = models.TextField(default="N/A")
    valuation_grade = models.TextField(default="N/A")
    quality_grade = models.TextField(default="N/A")  # shown in the lists' first grade column
    ai_grade = models.TextField(default="N/A")
    dtc = models.FloatField(null=True, blank=True)
    short_float = models.TextField(default="N/A")
    short_float_float = models.FloatField(null=True, blank=True)
    # From finviz's statistics, in percent: share of the stock held by institutions,
    # and how much institutions (3 months) and insiders (6 months) added or cut.
    inst_own = models.FloatField(null=True, blank=True)
    inst_trans = models.FloatField(null=True, blank=True)
    insider_trans = models.FloatField(null=True, blank=True)
    # Estimated dollars institutions added (negative: sold) last quarter, and the
    # daily-volume accumulation ratio and grade (see accumulation.py).
    inst_flow = models.FloatField(null=True, blank=True)
    up_down_volume = models.FloatField(null=True, blank=True)
    accumulation_grade = models.TextField(default="N/A")

    class Meta:
        indexes = [
            models.Index(fields=["-overall_score", "name"], name="summary_score_idx"),
            models.Index(fields=["industry", "-overall_score"], name="summary_industry_idx"),
            models.Index(fields=["-dtc", "name"], name="summary_dtc_idx"),
            models.Index(fields=["-inst_flow", "name"], name="summary_flow_idx"),
        ]

    def __str__(self):
        return self.name


class SiteFact(models.Model):
    """One piece of site-wide data, kept as JSON under a name:
    "market_brief" (the AI's summary of the week in the markets, with the trending
    stock), "economic_calendar" (upcoming reports and Fed meetings)."""

    key = models.TextField(primary_key=True)
    value = models.JSONField(default=dict)
    updated = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.key

    @classmethod
    def get(cls, key, default=None):
        fact = cls.objects.filter(key=key).first()
        return fact.value if fact else default

    @classmethod
    def put(cls, key, value):
        cls.objects.update_or_create(key=key, defaults={"value": value})


class GroupStats(models.Model):
    """Medians of the extra statistics (ROE, margins, ...) for one industry or sector.

    key is "industry:<name>" or "sector:<name>". Rebuilt after every grading.
    """

    key = models.TextField(primary_key=True)
    medians = models.JSONField(default=dict)  # statistic -> median (a number)
    counts = models.JSONField(default=dict)  # statistic -> how many stocks have it

    def __str__(self):
        return self.key


class CompanyReport(models.Model):
    """The longer reading for one stock's page, fetched weekly (pipeline/reports.py):
    financial statements, the latest SEC filing's discussion, insider trades,
    the largest funds holding it, and the AI's notes on the financials."""

    name = models.TextField(primary_key=True)  # ticker
    # {"years": ["2025", ...], "income": [{"label", "values": [...]}, ...], "balance": ..., "cash": ...}
    financials = models.JSONField(default=dict, blank=True)
    financials_updated = models.DateField(null=True, blank=True)
    # {"institutions": [...], "funds": [...], "breakdown": {...}}
    holders = models.JSONField(default=dict, blank=True)
    insiders = models.JSONField(default=list, blank=True)  # recent insider trades, newest first
    # {"form", "date", "url", "accession", "excerpt"}: the latest annual or quarterly report
    filing = models.JSONField(default=dict, blank=True)
    # The AI's notes on the statements and the filing, and what they were written from.
    commentary = models.JSONField(default=dict, blank=True)
    commentary_inputs = models.TextField(default="", blank=True)
    # {"history": [{"date", "estimate", "actual", "surprise"}, ...], "next": {...}} (pipeline/earnings.py)
    earnings = models.JSONField(default=dict, blank=True)
    # Q&A highlights from the last earnings call (Motley Fool transcript, summarised by AI):
    # {"url", "date", "quarter", "highlights": [{"q", "a"}, ...]}
    earnings_call = models.JSONField(default=dict, blank=True)
    updated = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.name


class GradeSnapshot(models.Model):
    """Each stock's overall grade and price on a Saturday, for the live track record
    (how each grade did until the next snapshot). Rows for SPY, QQQ and IWM hold the
    indexes' prices (no grade)."""

    taken = models.DateField()
    name = models.TextField()
    overall_score = models.FloatField(null=True, blank=True)
    overall_grade = models.TextField(default="N/A")
    price = models.FloatField(null=True, blank=True)
    mkt_cap = models.FloatField(null=True, blank=True)

    class Meta:
        unique_together = ("taken", "name")
        indexes = [models.Index(fields=["taken"], name="snapshot_taken_idx")]
