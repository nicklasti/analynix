"""Q&A highlights from each stock's last earnings call: the transcript from the Motley
Fool (found through its monthly sitemaps), with the Q&A part summarised by AI."""

import html
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import requests
from django.conf import settings

from myapp.models import CompanyReport, StockInfo

log = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}
SITEMAP = "https://www.fool.com/sitemap/{year}/{month:02d}"
LINK = re.compile(
    r"https://www\.fool\.com/earnings/call-transcripts/(\d{4})/(\d{2})/(\d{2})/"
    r"[a-z0-9-]*?-([a-z0-9.]+)-q(\d)-(\d{4})-earnings-call-transcript/?"
)
MONTHS_BACK = 4  # a company reports every 3 months
WORKERS = 4
QA_CHARS = 45000  # about 11k tokens: enough for the whole Q&A of nearly every call
PAIRS = 5

PROMPT = (
    "You summarise the question-and-answer part of a company's earnings call for beginner "
    "investors. Pick the most useful exchanges: the ones about the business itself (demand, "
    "pricing, margins, new products, guidance, spending, competition, risks). Skip greetings and "
    "repeats. Paraphrase both sides in plain, short words; keep real numbers. Third person for "
    "the company (\"Management said...\" is not needed: just state the answer). "
    f"Reply with a JSON object: {{\"highlights\": [{{\"q\": ..., \"a\": ...}}, ...]}} with up to {PAIRS} "
    "pairs; each q at most 20 words, each a at most 35 words. If the text has no Q&A, reply "
    '{"highlights": []}.'
)


def _months(on, count=MONTHS_BACK):
    year, month = on.year, on.month
    for _ in range(count):
        yield year, month
        month -= 1
        if month == 0:
            year, month = year - 1, 12


def transcript_links(on=None):
    """{ticker: {"url", "date", "quarter"}} for the latest call of each company in the
    sitemaps of the past few months."""
    on = on or date.today()
    found = {}
    for year, month in _months(on):
        try:
            response = requests.get(SITEMAP.format(year=year, month=month), headers=HEADERS, timeout=60)
            response.raise_for_status()
        except requests.RequestException as error:
            log.warning("Transcript sitemap %s/%s failed: %s", year, month, error)
            continue
        for match in LINK.finditer(response.text):
            ticker = match.group(4).upper().replace(".", "-")
            day = f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
            if ticker not in found or day > found[ticker]["date"]:
                found[ticker] = {"url": match.group(0), "date": day, "quarter": f"Q{match.group(5)} {match.group(6)}"}
    return found


def transcript_text(page):
    """The transcript's words, without the page around it."""
    start = page.find('class="article-body')
    body = page[start:] if start >= 0 else page
    for stop in ("This article is a transcript of this conference call", "Premium Investing Services"):
        end = body.find(stop)
        if end > 0:
            body = body[:end]
            break
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", body)).split())


QA_START = re.compile(
    r"question-and-answer|questions? and answers?|q&a session|(?:open|turn) (?:it|the (?:call|line|floor)) "
    r"(?:up |over )?(?:for|to) questions|first question",
    re.I,
)


def qa_part(text):
    """The Q&A part of a transcript (from where questions start), capped in length."""
    skip = len(text) // 5  # the summary at the top can mention "Q&A" too
    match = QA_START.search(text, skip)
    start = match.start() if match else len(text) * 2 // 5
    return text[start:start + QA_CHARS]


def summarise(client, model, company, qa):
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": f"Company: {company}\n\n{qa}"},
        ],
        response_format={"type": "json_object"},
    )
    reply = json.loads(response.choices[0].message.content or "{}")
    pairs = []
    for item in reply.get("highlights") or []:
        if isinstance(item, dict) and item.get("q") and item.get("a"):
            pairs.append({"q": " ".join(str(item["q"]).split()), "a": " ".join(str(item["a"]).split())})
    return pairs[:PAIRS]


def update_earnings_calls(tickers=None):
    """Summarise each stock's latest call that isn't saved yet. Returns counts."""
    if not settings.OPENAI_API_KEY:
        log.warning("OPENAI_API_KEY is not set; skipping earnings call highlights")
        return {"saved": 0, "skipped": "no OPENAI_API_KEY"}
    from openai import OpenAI  # only needed here

    links = transcript_links()
    names = dict(StockInfo.objects.filter(name__in=list(links)).values_list("name", "company_name"))
    if tickers:
        names = {k: v for k, v in names.items() if k in set(tickers)}
    saved_urls = dict(CompanyReport.objects.filter(name__in=list(names)).values_list("name", "earnings_call"))
    todo = [t for t in sorted(names) if (saved_urls.get(t) or {}).get("url") != links[t]["url"]]
    log.info("Earnings calls: %d transcripts found, %d to summarise", len(links), len(todo))
    client = OpenAI(api_key=settings.OPENAI_API_KEY, max_retries=4, timeout=120)
    model = settings.OPENAI_MODEL
    counts = {"saved": 0, "failed": 0}

    def work(ticker):
        link = links[ticker]
        page = requests.get(link["url"], headers=HEADERS, timeout=60)
        page.raise_for_status()
        pairs = summarise(client, model, names[ticker], qa_part(transcript_text(page.text)))
        return ticker, {**link, "highlights": pairs}

    def safe(ticker):
        try:
            return work(ticker)
        except Exception as error:  # one bad page shouldn't stop the rest
            if getattr(error, "status_code", None) == 401:
                raise
            log.warning("Earnings call failed for %s: %s", ticker, error)
            return ticker, None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for number, (ticker, call) in enumerate(pool.map(safe, todo), 1):
            if call and call["highlights"]:
                CompanyReport.objects.get_or_create(name=ticker)
                CompanyReport.objects.filter(name=ticker).update(earnings_call=call)
                counts["saved"] += 1
            else:
                counts["failed"] += 1
            if number % 100 == 0:
                log.info("Earnings calls: %d/%d done", number, len(todo))
    log.info("Earnings calls: saved %d, failed %d", counts["saved"], counts["failed"])
    return counts
