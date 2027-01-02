"""The AI-made daily games: market connections and market news trivia.

make_games() runs just after midnight New York time and saves the day's puzzles as
SiteFact "game_connections:<date>" and "game_trivia:<date>". The pages show the
newest saved puzzle (today's, or the day before's if the night job hasn't run yet).
"""

import json
import logging
import re
from datetime import timedelta

from django.conf import settings

from myapp.models import SiteFact, StockSummary

from .market import _big_company_news, market_headlines, today

log = logging.getLogger(__name__)

CONNECTIONS_PROMPT = (
    "You make a daily word-grouping puzzle for a stock market website, like the New York "
    "Times 'Connections' game. Pick 16 words or short names that split into exactly 4 "
    "hidden groups of 4. Every group must be about markets, investing, money, the economy "
    "or well-known companies, their products and founders.\n"
    "Rules:\n"
    "- Every entry is a real word, phrase or well-known name that people recognize: no "
    "made-up abbreviations, no digits, at most 2 words and 14 letters.\n"
    "- Each entry belongs to exactly one group, and the answer feels obvious once revealed.\n"
    "- Make it tricky: at least 3 entries should look like they fit a second group (red "
    "herrings), so the solver must think.\n"
    "- Groups go from easy (1) to hard (4). Group 4 is wordplay, e.g. words that come "
    "before or after a market word, hidden words, homophones, things that also mean "
    "something outside finance.\n"
    "- Vary the themes day to day; don't reuse any of the recent group titles you are given.\n\n"
    "Example of the style (don't copy it): {\"groups\": ["
    "{\"title\": \"Market animals\", \"words\": [\"bull\", \"bear\", \"hawk\", \"dove\"]}, "
    "{\"title\": \"Things a stock can do\", \"words\": [\"split\", \"rally\", \"dip\", \"tank\"]}, "
    "{\"title\": \"Warren Buffett's companies\", \"words\": [\"geico\", \"dairy queen\", \"see's\", \"duracell\"]}, "
    "{\"title\": \"___ market\", \"words\": [\"flea\", \"black\", \"super\", \"stock\"]}]} "
    "(here TANK and STOCK are red herrings: a tank is also an animal-ish army word, STOCK also "
    "fits 'things a stock can do' at a glance).\n\n"
    'Reply with a JSON object: {"groups": [{"title": short group name, "words": [4 entries]}, '
    '... 4 groups, easiest first]}. '
    "Writing style: everything lowercase, as if always mid-sentence: no capital at the "
    "start, and names lowercase too (nvidia, the fed, wall street). Only acronyms and "
    "tickers stay in capitals (USD, CPI, IPO, NVDA), and so do abbreviations like M/M, Y/Y, MoM, YoY, QoQ, EPS."
)

TRIVIA_PROMPT = (
    "You write a daily 10-question multiple-choice quiz for a stock website whose readers "
    "follow markets and want to be challenged. Mix two kinds of question:\n"
    "1. About 5 on general market knowledge worth knowing: market history and famous "
    "episodes (crashes, bubbles, record days, landmark deals and IPOs), how markets and the "
    "economy work (the Fed and its tools, bonds and yields, options, short selling, "
    "earnings, valuation measures, index rules and makeup), market structure and "
    "regulation, famous investors, and notable companies and their history. These should "
    "be hard to guess: specific, not trivia anyone would know, but facts a serious investor "
    "should know. Use only facts you are sure of.\n"
    "2. About 5 on the latest news, from what you're given: what a report showed, what a "
    "deal or decision was, why something moved, which sector or industry led or lagged. "
    "Don't ask which single stock rose or fell the most, and don't ask anything that's just "
    "a number read off a list.\n"
    "Three believable wrong options from the same category, only one right answer, under 20 "
    "words per question, short options. Never invent facts. Whenever you name a company, add "
    "its US ticker in parentheses, e.g. Nvidia (NVDA), in the question, the options and the "
    "why; leave it off for companies not listed in the US. Never repeat or closely reword a question from avoid_questions.\n"
    "The why: 1-2 sentences, informational, written for a smart reader. The answer is shown "
    "already, so don't restate it or say it's correct: go straight to one useful fact or bit of context that goes beyond the question. Don't explain "
    "things any investor knows, don't define common terms (stock, index, the fed, CPI, EPS), "
    "and only spell out an acronym if it's uncommon. Neutral, factual tone: no hype, no "
    "jokes, no exclamation marks, no advice, no talking to the reader. No final period.\n"
    "Writing style: everything lowercase, as if always mid-sentence: no capital at the "
    "start, and names lowercase too (nvidia, the fed, wall street). Only acronyms and "
    "tickers stay in capitals (USD, CPI, IPO, NVDA), and so do abbreviations like M/M, Y/Y, MoM, YoY, QoQ, EPS.\n\n"
    'Reply with a JSON object: {"questions": [{"q": question, "options": [4 strings], '
    '"answer": index 0-3 of the right option, "why": the explanation}, '
    "... exactly 10]}."
)


def _client():
    from openai import OpenAI

    return OpenAI(api_key=settings.OPENAI_API_KEY, max_retries=4, timeout=180)


def _ask(client, prompt, payload):
    try:
        return _ask_model(client, prompt, payload, settings.OPENAI_GAMES_MODEL)
    except Exception as error:
        if settings.OPENAI_GAMES_MODEL == settings.OPENAI_MODEL:
            raise
        log.warning("Games model %s failed (%s); using %s", settings.OPENAI_GAMES_MODEL, error, settings.OPENAI_MODEL)
        return _ask_model(client, prompt, payload, settings.OPENAI_MODEL)


def _ask_model(client, prompt, payload, model):
    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": prompt}, {"role": "user", "content": json.dumps(payload)}],
        response_format={"type": "json_object"},
    )
    return json.loads(response.choices[0].message.content or "{}")


def clean_connections(reply):
    """The 4 groups if the puzzle is well formed (16 different words), else None."""
    groups = []
    seen = set()
    for group in (reply or {}).get("groups") or []:
        if not isinstance(group, dict):
            return None
        words = [str(w).strip() for w in group.get("words") or []]
        title = str(group.get("title") or "").strip()
        keys = [w.upper() for w in words]
        if len(words) != 4 or not title or any(not w or len(w) > 16 or k in seen or not re.fullmatch(r"[A-Z][A-Z .'&-]*", k) for w, k in zip(words, keys)):
            return None
        seen.update(keys)
        groups.append({"title": title, "words": words})
    return groups if len(groups) == 4 else None


def clean_trivia(reply):
    questions = []
    for item in (reply or {}).get("questions") or []:
        if not isinstance(item, dict):
            continue
        options = [str(o).strip() for o in item.get("options") or []]
        answer = item.get("answer")
        if len(options) != 4 or len(set(options)) != 4 or not isinstance(answer, int) or not 0 <= answer <= 3 or not item.get("q"):
            continue
        questions.append({"q": str(item["q"]).strip(), "options": options, "answer": answer, "why": str(item.get("why") or "").strip()})
    return questions[:10] if len(questions) >= 8 else None


def shuffle_options(questions):
    """Put each right answer in a truly random spot, spread so no letter shows up more than
    3 times in a quiz (the AI tends to put the answer first)."""
    import random

    rand = random.SystemRandom()
    spots = [0, 1, 2, 3] * 3
    rand.shuffle(spots)
    out = []
    for n, q in enumerate(questions):
        wrong = [o for i, o in enumerate(q["options"]) if i != q["answer"]]
        rand.shuffle(wrong)
        spot = spots[n % len(spots)]
        options = wrong[:spot] + [q["options"][q["answer"]]] + wrong[spot:]
        out.append({**q, "options": options, "answer": spot})
    return out


def recent_questions(on, days=30):
    """Questions from the last month's quizzes, so they don't come back."""
    asked = []
    for n in range(1, days + 1):
        quiz = SiteFact.get(f"game_trivia:{(on - timedelta(days=n)).isoformat()}") or {}
        asked += [q["q"] for q in quiz.get("questions") or []]
    return asked


def recent_titles(on, days=21):
    titles = []
    for n in range(1, days + 1):
        puzzle = SiteFact.get(f"game_connections:{(on - timedelta(days=n)).isoformat()}") or {}
        titles += [g["title"] for g in puzzle.get("groups", [])]
    return titles


def make_connections(client, on):
    for _ in range(3):
        groups = clean_connections(_ask(client, CONNECTIONS_PROMPT, {"date": on.isoformat(), "recent_group_titles": recent_titles(on)}))
        if groups:
            SiteFact.put(f"game_connections:{on.isoformat()}", {"date": on.isoformat(), "groups": groups})
            return True
    log.warning("Connections: no well-formed puzzle after 3 tries")
    return False


TICKER_PROMPT = (
    "Here is a quiz as JSON. After every publicly traded company named in a question, an "
    "option or a why, add its stock ticker in parentheses, e.g. Nvidia (NVDA), unless it is "
    "already there. Never guess a ticker: if you are not sure of it, leave it off. Change nothing else, including the lowercase style: same questions, same "
    "order, same answers. Reply with the same JSON shape."
)


def add_tickers(client, questions):
    """The quiz with tickers after company names (an AI pass), or the quiz unchanged if the
    reply doesn't line up with it."""
    try:
        fixed = clean_trivia(_ask(client, TICKER_PROMPT, {"questions": questions}))
    except Exception as error:
        log.warning("Adding tickers failed: %s", error)
        return questions
    if not fixed or len(fixed) != len(questions) or any(f["answer"] != q["answer"] for f, q in zip(fixed, questions)):
        return questions
    return fixed


def make_trivia(client, on):
    try:
        headlines = market_headlines()
    except Exception as error:
        log.warning("finviz market news failed: %s", error)
        headlines = []
    news, moves = _big_company_news(on - timedelta(days=1))
    brief = SiteFact.get("market_brief", {}) or {}
    movers = [r for r in (SiteFact.get("movers", {}) or {}).get("rows", []) if r.get("day_pct") is not None]
    names = dict(StockSummary.objects.filter(mkt_cap__gte=10e9).values_list("name", "company_name"))
    big_movers = sorted((r for r in movers if r["name"] in names), key=lambda r: r["day_pct"])
    calendar = (SiteFact.get("economic_calendar", {}) or {}).get("events", [])
    since = (on - timedelta(days=3)).isoformat()
    payload = {
        "today": on.isoformat(),
        "week_summary": {"headline": brief.get("headline"), "summary": brief.get("summary"), "themes": brief.get("themes")},
        "biggest_gainers_last_session": [{"ticker": r["name"], "company": names[r["name"]], "change_pct": r["day_pct"]} for r in big_movers[-8:]],
        "biggest_losers_last_session": [{"ticker": r["name"], "company": names[r["name"]], "change_pct": r["day_pct"]} for r in big_movers[:8]],
        "economic_reports": [e for e in calendar if since <= e.get("date", "") <= on.isoformat() and e.get("actual")][:15],
        "market_headlines": headlines,
        "big_company_headlines": news,
        "biggest_stocks_this_week": sorted(moves, key=lambda m: abs(m["week_change_pct"]), reverse=True)[:20],
    }
    key = f"game_trivia:{on.isoformat()}"
    old = SiteFact.get(key) or {}
    # A quiz remade on the same day gets all new questions.
    retired = (old.get("retired") or []) + [q["q"] for q in old.get("questions") or []]
    payload["avoid_questions"] = retired + recent_questions(on)
    for _ in range(2):
        questions = clean_trivia(_ask(client, TRIVIA_PROMPT, payload))
        if questions:
            questions = shuffle_options(add_tickers(client, questions))
            SiteFact.put(key, {"date": on.isoformat(), "questions": questions, "retired": retired})
            return True
    log.warning("Trivia: no usable quiz after 2 tries")
    return False


def make_games(on=None, force=False, only=None):
    """Today's connections and trivia (skips one that already exists; `only` limits it to
    one game). Returns what was made."""
    on = on or today()
    if not settings.OPENAI_API_KEY:
        return {}
    client = _client()
    made = {}
    for name, maker in (("connections", make_connections), ("trivia", make_trivia)):
        if only and name != only:
            continue
        if not force and SiteFact.get(f"game_{name}:{on.isoformat()}"):
            made[name] = "already"
            continue
        try:
            made[name] = maker(client, on)
        except Exception as error:
            log.warning("Making %s failed: %s", name, error)
            made[name] = False
    return made


def fix_trivia_tickers(on=None):
    """Add missing tickers to a saved quiz (today's by default)."""
    on = on or today()
    key = f"game_trivia:{on.isoformat()}"
    quiz = SiteFact.get(key)
    if not quiz or not settings.OPENAI_API_KEY:
        return False
    quiz["questions"] = add_tickers(_client(), quiz["questions"])
    SiteFact.put(key, quiz)
    return True


def latest(name, on=None, days_back=3):
    """The newest saved puzzle: today's or from the last few days. None if none."""
    on = on or today()
    for n in range(days_back + 1):
        puzzle = SiteFact.get(f"game_{name}:{(on - timedelta(days=n)).isoformat()}")
        if puzzle:
            return puzzle
    return None
