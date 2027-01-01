"""The AI-made daily games: market connections and market news trivia.

make_games() runs just after midnight New York time and saves the day's puzzles as
SiteFact "game_connections:<date>" and "game_trivia:<date>". The pages show the
newest saved puzzle (today's, or the day before's if the night job hasn't run yet).
"""

import json
import logging
from datetime import timedelta

from django.conf import settings

from myapp.models import SiteFact

from .market import _big_company_news, market_headlines, today

log = logging.getLogger(__name__)

CONNECTIONS_PROMPT = (
    "You make a daily word-grouping puzzle for a stock market website, in the style of a "
    "'connections' game. Make 16 words or short phrases (1-2 words, max 14 characters "
    "each) that split into exactly 4 hidden groups of 4. Everything must relate to "
    "markets, investing, finance, the economy or famous companies and their products. "
    "Be creative and varied: mix categories like jargon, tickers, company founders, "
    "things that can 'split', candlestick patterns, Fed words, famous crashes, slang, "
    "words hidden inside tickers, 'bull ___', etc. Make it tricky: include red herrings "
    "that seem to fit two groups, but every word must belong to exactly one group, and "
    "the answer must be clear once known. Difficulty: group 1 easy, 2 medium, 3 hard, 4 "
    "trickiest (wordplay). Don't reuse any of the recent group titles you are given.\n\n"
    'Reply with a JSON object: {"groups": [{"title": short group name, "words": [4 words '
    'in UPPERCASE]}, ... 4 groups, easiest first]}.'
)

TRIVIA_PROMPT = (
    "You write a daily 10-question multiple-choice quiz about the latest stock market "
    "news for a stock website. You get today's date and the latest headlines. Each "
    "question must be answerable from the headlines and about something that actually "
    "happened in them (moves, earnings, deals, the economy, the Fed, big companies). Mix "
    "easy and hard. Keep each question under 20 words, four short answer options, only "
    "one correct. Never invent facts.\n\n"
    'Reply with a JSON object: {"questions": [{"q": question, "options": [4 strings], '
    '"answer": index 0-3 of the right option, "why": one short sentence explaining it}, '
    "... exactly 10]}."
)


def _client():
    from openai import OpenAI

    return OpenAI(api_key=settings.OPENAI_API_KEY, max_retries=4, timeout=180)


def _ask(client, prompt, payload):
    response = client.chat.completions.create(
        model=settings.OPENAI_MODEL,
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
        words = [str(w).strip().upper() for w in group.get("words") or []]
        title = str(group.get("title") or "").strip()
        if len(words) != 4 or not title or any(not w or len(w) > 16 or w in seen for w in words):
            return None
        seen.update(words)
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


def make_trivia(client, on):
    try:
        headlines = market_headlines()
    except Exception as error:
        log.warning("finviz market news failed: %s", error)
        headlines = []
    news, moves = _big_company_news(on - timedelta(days=1))
    payload = {
        "today": on.isoformat(),
        "market_headlines": headlines,
        "big_company_headlines": news,
        "biggest_stocks_this_week": sorted(moves, key=lambda m: abs(m["week_change_pct"]), reverse=True)[:20],
    }
    for _ in range(2):
        questions = clean_trivia(_ask(client, TRIVIA_PROMPT, payload))
        if questions:
            SiteFact.put(f"game_trivia:{on.isoformat()}", {"date": on.isoformat(), "questions": questions})
            return True
    log.warning("Trivia: no usable quiz after 2 tries")
    return False


def make_games(on=None):
    """Today's connections and trivia (skips one that already exists). Returns what was made."""
    on = on or today()
    if not settings.OPENAI_API_KEY:
        return {}
    client = _client()
    made = {}
    for name, maker in (("connections", make_connections), ("trivia", make_trivia)):
        if SiteFact.get(f"game_{name}:{on.isoformat()}"):
            made[name] = "already"
            continue
        try:
            made[name] = maker(client, on)
        except Exception as error:
            log.warning("Making %s failed: %s", name, error)
            made[name] = False
    return made


def latest(name, on=None, days_back=3):
    """The newest saved puzzle: today's or from the last few days. None if none."""
    on = on or today()
    for n in range(days_back + 1):
        puzzle = SiteFact.get(f"game_{name}:{(on - timedelta(days=n)).isoformat()}")
        if puzzle:
            return puzzle
    return None
