"""Optional AI analyst write-up and grade for each stock (OpenAI).

One request per stock returns a JSON object, replacing the old seven-message
conversation and the sentence filters that tried to clean up its replies.
"""

import json
import logging
import re
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, timedelta

from django.conf import settings

from myapp.grading import GRADES, METRICS, NO_GRADE
from myapp.models import CompanyReport, StockInfo, StockSummary

from .formatting import display_timestamp
from .market import market_context, report_date
from .market import today as market_today
from .news import AI_FACTS, AI_RATINGS, recent_news

log = logging.getLogger(__name__)

# Bump when the prompt or the reply format changes: every stock is then
# re-analysed on the next run, even if its write-up is less than a week old.
PROMPT_VERSION = 7  # 7: strengths/weaknesses about the business, not metrics; no economic-report catalysts; 6: next earnings date from Yahoo too, m/d dates, earnings catalyst says what matters; 4: company description and catalysts instead of bottom line, numbers and thesis; 5: more depth

SYSTEM_PROMPT = (
    "You are a stock analyst writing for beginner investors on a stock-screening website. "
    "Write the way a smart friend would explain it: short sentences, everyday words, no jargon "
    "(if a finance term is unavoidable, explain it in a few words). No filler or hype: never use "
    "phrases like 'it is important to note', 'robust', 'well-positioned', 'navigate', 'landscape' "
    "or 'overall'. Be direct and specific, and use numbers where they help. Third person only "
    "(never 'I' or 'you').\n\n"
    "You are given the company's profile, its numbers next to the median of similar companies "
    "with a letter grade for each (how it ranks against them), extra statistics, recent analyst "
    "rating changes, the past week's headlines and, when available, highlights from the Q&A of "
    "its last earnings call (last_earnings_call: what analysts asked and what management said; "
    "use these for what the business is focused on and what the next report should show). Combine these with what you know about the "
    "company: its products, customers, competitors, market position and industry trends. Do not "
    "invent recent events or numbers; recent events must come from the headlines given.\n\n"
    "The first message tells you today's date, what is moving the whole market this week and the "
    "economic calendar (reports and Fed meetings). Mind the dates: anything dated before today has "
    "already happened, so never call it upcoming. Write dates as month/day without the year, "
    "like 12/15 (never 2026-12-15). The stock's earnings date is given as "
    "last_earnings_report (already happened) or next_earnings_report (coming up); only mention an "
    "upcoming earnings date if next_earnings_report is given. Bring in the market news or a report "
    "only where it really matters for this company (for example rate decisions for banks, a big "
    "story about the company itself, or an industry-wide event), not as filler.\n\n"
    "Reply with a JSON object with these keys:\n"
    '"description": 3-5 sentences on what the company does and how it makes money, a step past '
    "the basics: its main products or services and who buys them, roughly how its sales split "
    "if one part dominates, and what sets it apart from similar companies (its niche, scale, "
    "technology, business model, key customers or where it sits in its industry). Name its main "
    "competitors. Facts, not opinions on the stock.\n"
    '"strengths": 3 points (an array of strings) about what the business itself does well today: '
    "products customers prefer and why, pricing power, cost or scale advantages, customer lock-in, "
    "market position against named rivals, management execution, a strong balance sheet.\n"
    '"weaknesses": 3 points about the business\'s own problems today: products losing ground, '
    "reliance on one customer, product or region, rising costs, weak execution, heavy debt, "
    "a business model under pressure.\n"
    "Strengths and weaknesses are about the business, not the stock: never about valuation "
    "(P/E, P/S, price vs. 52-week high), the share price, beta, short interest, ownership or the "
    "grades on the page, and never a list of ratios. Use a number only to back up a business point "
    "(e.g. 'Services, now 26% of sales, earn far higher margins than hardware').\n"
    '"opportunities": 3 points about outside trends or upcoming events that could help it.\n'
    '"threats": 3 points about outside risks that could hurt it: competitors, regulation, the '
    "economy, industry changes.\n"
    "Every point must be specific to this company, name the product, number, rival or event it is "
    "about, and be at most 25 words. Do not repeat the same "
    "idea in two places, and do not just restate the grades.\n"
    '"catalysts": 3-5 points (an array of strings): specific things coming up that could move the '
    "stock, with a date or time frame where known: an earnings report, a product launch, a drug "
    "trial or approval decision, a big contract, a court ruling, an index change, an investor day. "
    "Never routine economic reports or the regular Fed meetings (inflation, jobs, GDP, retail "
    "sales): they come every month and are obvious. A wider event is fine when it is out of the "
    "ordinary and matters for this company or its industry: a presidential address or executive "
    "order on trade, a tariff deadline, a government shutdown, an OPEC meeting for oil companies, "
    "new drug-pricing rules for drug makers, a chip export rule for chip makers; say why it matters "
    "for this company. Only events that have not happened "
    "yet; at most 25 words each, saying why it matters. Not the same as the opportunities above. "
    "For the earnings report, give its date and say what the company most needs to show about "
    "the business, e.g. 'On 1/28, update on data-center demand and whether margins hold.' Never "
    "just 'earnings' or that it needs to beat estimates (that is obvious).\n"
    '"news": 1-3 sentences on what the past week\'s headlines mean for the stock, or "No major '
    'news this week." if nothing stands out.\n'
    '"grade": how attractive the stock is as an investment now, weighing quality, growth, price '
    "and risk. Use the full range; C is average. Exactly one of: " + ", ".join(GRADES) + "."
)

# Headlines sent to the model (newest first); more would add cost but little insight.
AI_HEADLINES = 15

# Requests to OpenAI at a time. One at a time took most of a day for every stock.
AI_WORKERS = 8

# For each metric: the StockInfo field with the stock's value and the one with the industry median.
METRIC_DISPLAY_FIELDS = {
    "revenue": ("revenue_short", "avg_rev"),
    "rev_growth": ("rev_growth", "avg_rev_growth"),
    "ebitda_growth": ("ebitda_growth", "avg_ebitda_growth"),
    "eps_growth_fwd": ("eps_growth_fwd", "avg_eps_growth_fwd"),
    "profit": ("profit_short", "avg_profit"),
    "profit_margin": ("profit_margin", "avg_profit_margin"),
    "pe": ("pe", "avg_pe"),
    "fwdpe": ("fwdpe", "avg_fwdpe"),
    "peg": ("peg", "avg_peg"),
    "eps": ("eps", "avg_eps"),
    "ps": ("ps", "avg_ps"),
    "pb": ("pb", "avg_pb"),
}


def parse_grade(value):
    """'B+', 'b plus', 'Grade: B+.' -> 'B+'; anything else -> 'N/A'."""
    text = str(value or "").strip().upper().rstrip(".")
    text = text.replace("PLUS", "+").replace("MINUS", "-").replace("−", "-").replace("–", "-")
    text = text.replace(" ", "")
    match = re.search(r"(?:^|[^A-Z])([A-DF][+-]?)$", text)
    return match.group(1) if match and match.group(1) in GRADES else NO_GRADE


def stock_payload(stock, on=None):
    """The facts the model is given about one stock (not its overall grade)."""
    metrics = {}
    for metric in METRICS:
        value_field, median_field = METRIC_DISPLAY_FIELDS[metric.key]
        median = getattr(stock, median_field)
        metrics[metric.label] = {
            "value": getattr(stock, value_field),
            "industry_median": "N/A" if median is None else median,
            "grade": getattr(stock, metric.grade_field),
        }
    news = stock.stock_news if isinstance(stock.stock_news, list) else []
    facts = stock.key_facts if isinstance(stock.key_facts, dict) else {}
    ratings = stock.analyst_ratings if isinstance(stock.analyst_ratings, list) else []
    payload = {
        "ticker": stock.name,
        "company": stock.company_name,
        "sector": stock.sector,
        "industry": stock.industry,
        "profile": (stock.profile or "")[:1500],
        "price": stock.stock_price,
        "market_cap": stock.mkt_cap_short,
        "beta": stock.beta,
        "short_float": stock.short_float,
        "metrics": metrics,
        "more_statistics": {k: v for k, v in facts.items() if k in AI_FACTS},
        "recent_analyst_ratings": ratings[:AI_RATINGS],
        "headlines_past_week": [
            {"title": item.get("Article"), "source": item.get("Source"), "date": (item.get("Date") or "")[:10]}
            for item in recent_news(news, ticker=stock.name, company=stock.company_name)[:AI_HEADLINES]
        ],
    }
    # finviz shows the last earnings date until the next one is set: say which it is.
    payload["more_statistics"].pop("Earnings", None)
    on = on or market_today()
    report, call = CompanyReport.objects.filter(name=stock.name).values_list("earnings", "earnings_call").first() or (None, None)
    if isinstance(call, dict) and call.get("highlights"):
        payload["last_earnings_call"] = {"date": call.get("date"), "q_and_a": call["highlights"]}
    found = report_date(facts, report, on)
    if found:
        day, timing, ahead = found
        key = "next_earnings_report" if ahead else "last_earnings_report"
        payload[key] = f"{day.month}/{day.day} {timing}".strip()
    return payload


def _text(value):
    return " ".join(str(value or "").split())


def _points(value):
    """A list of short strings, whether the model sent a list or one string."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [_text(item) for item in value if _text(item)][:4]


def needs_analysis(analysis, cutoff):
    """Whether a stock's write-up is missing, older than `cutoff`, or from an older prompt."""
    if not isinstance(analysis, dict) or not analysis.get("as_of"):
        return True
    return analysis["as_of"] < cutoff or analysis.get("version", 1) < PROMPT_VERSION


def context_message(context=None):
    """The shared first message: today's date, the week in the markets and the calendar."""
    return "Context (the same for every stock): " + json.dumps(context if context is not None else market_context())


def analyze_stock(client, model, stock, context=None):
    """Ask the model about one stock.

    Returns (the dict saved in StockInfo.gpt_analysis, (input tokens, output tokens)).
    """
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "system", "content": context_message(context)},
            {"role": "user", "content": json.dumps(stock_payload(stock, on=_context_date(context)))},
        ],
        response_format={"type": "json_object"},
    )
    reply = json.loads(response.choices[0].message.content or "{}")
    usage = getattr(response, "usage", None)
    tokens = (getattr(usage, "prompt_tokens", 0) or 0, getattr(usage, "completion_tokens", 0) or 0)
    analysis = {
        "description": _text(reply.get("description")),
        "strengths": _points(reply.get("strengths")),
        "weaknesses": _points(reply.get("weaknesses")),
        "opportunities": _points(reply.get("opportunities")),
        "threats": _points(reply.get("threats")),
        "catalysts": _points(reply.get("catalysts")),
        "news": _text(reply.get("news")),
        "grade": parse_grade(reply.get("grade")),
        "update_time": display_timestamp(),
        "as_of": date.today().isoformat(),
        "model": model,
        "version": PROMPT_VERSION,
    }
    return analysis, tokens


def _context_date(context):
    try:
        return date.fromisoformat(context["today"]) if context else None
    except (KeyError, TypeError, ValueError):
        return None


def stocks_to_analyse(tickers=None, max_age_days=7):
    """Tickers that need a (new) write-up, in the order to do them.

    Stocks with no write-up go first, then the largest companies (the most looked
    at), so if the credits run out partway the gaps are where few people look.
    Stocks without an overall grade (preferred shares and the like) are skipped.
    """
    if tickers:
        return sorted(tickers)
    cutoff = (date.today() - timedelta(days=max_age_days)).isoformat()
    rows = StockInfo.objects.exclude(overall_grade=NO_GRADE).values_list("name", "mkt_cap", "gpt_analysis")
    todo = [
        (bool(isinstance(analysis, dict) and analysis.get("as_of")), -(mkt_cap or 0), name)
        for name, mkt_cap, analysis in rows
        if needs_analysis(analysis, cutoff)
    ]
    return [name for *_, name in sorted(todo)]


def _out_of_credits(error):
    return bool(
        {getattr(error, "type", None), getattr(error, "code", None)} & {"insufficient_quota", "credit_balance_exhausted"}
    )


def _bad_key(error):
    """The API key is wrong or expired (HTTP 401): every request would fail."""
    return getattr(error, "status_code", None) == 401 or getattr(error, "code", None) == "invalid_api_key"


def run_ai_analysis(tickers=None, limit=None, max_age_days=7, workers=AI_WORKERS):
    """Write up each graded stock whose write-up is missing, older than max_age_days
    or from an older prompt (see PROMPT_VERSION). Several requests run at once.
    """
    if not settings.OPENAI_API_KEY:
        log.warning("OPENAI_API_KEY is not set; skipping the AI analysis")
        return {"analysed": 0, "failed": 0, "skipped": "no OPENAI_API_KEY"}
    from openai import OpenAI  # only needed here

    client = OpenAI(api_key=settings.OPENAI_API_KEY, max_retries=4, timeout=120)
    model = settings.OPENAI_MODEL
    context = market_context()  # read once: the same for every stock
    names = stocks_to_analyse(tickers, max_age_days)
    if limit:
        names = names[:limit]
    log.info("AI analysis: %d stocks to do", len(names))

    summary = {"analysed": 0, "failed": 0, "input_tokens": 0, "output_tokens": 0}

    def collect(future, name):
        try:
            analysis, (used_in, used_out) = future.result()
        except Exception as error:
            if _out_of_credits(error):
                summary["skipped"] = "the OpenAI account has no credits (add some at platform.openai.com)"
            elif _bad_key(error):
                summary["skipped"] = "the OpenAI API key is wrong or expired (set a new OPENAI_API_KEY)"
            else:
                log.warning("AI analysis failed for %s: %s", name, error)
            summary["failed"] += 1
            return
        StockInfo.objects.filter(name=name).update(gpt_analysis=analysis)
        StockSummary.objects.filter(name=name).update(ai_grade=analysis["grade"])
        summary["analysed"] += 1
        summary["input_tokens"] += used_in
        summary["output_tokens"] += used_out
        if summary["analysed"] % 100 == 0:
            log.info("AI analysis: %d of %d stocks done", summary["analysed"], len(names))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {}
        for name in names:
            if summary.get("skipped"):
                # Every further request would fail the same way.
                log.error("Stopping the AI analysis: %s", summary["skipped"])
                break
            # Read in this thread; the workers only talk to OpenAI.
            stock = StockInfo.objects.defer("prices", "dates").filter(name=name).first()
            if stock is None:
                continue  # removed since the list was made
            pending[pool.submit(analyze_stock, client, model, stock, context)] = name
            if len(pending) >= workers * 2:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    collect(future, pending.pop(future))
        for future in list(pending):
            collect(future, pending.pop(future))
    return summary

