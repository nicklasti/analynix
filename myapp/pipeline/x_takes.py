"""What people on X are saying about the trending stocks, via xAI's Grok and its X search.

For each trending stock in the market brief, Grok searches the past week of posts
(long threads and write-ups most of all) and returns one short line plus two or three
takeaways, shown under the stock on the calendar's Trending card ("more").
"""

import json
import logging
from datetime import timedelta

import requests
from django.conf import settings

log = logging.getLogger(__name__)

API = "https://api.x.ai/v1"
MAX_STOCKS = 8

PROMPT = (
    "You help a stock website for beginner investors. Search X for posts from the past "
    "week about the stock below. Focus on long threads, detailed write-ups and posts from "
    "analysts, traders and journalists with real information; skip hype, memes, price "
    "calls and ads. Only use what you find; never invent facts or numbers.\n\n"
    "Reply with only a JSON object:\n"
    '"line": one short sentence (under 20 words) on the main thing people on X are '
    'discussing about it this week, or "" if nothing worthwhile.\n'
    '"points": 2-3 short takeaways (under 20 words each) worth knowing from the best '
    "posts, plain words, no hashtags or handles. [] if nothing worthwhile."
)


def _text(data):
    """The reply text from a Responses or Chat Completions answer."""
    if isinstance(data.get("output_text"), str):
        return data["output_text"]
    parts = []
    for item in data.get("output") or []:
        for content in item.get("content") or [] if isinstance(item, dict) else []:
            if isinstance(content, dict) and isinstance(content.get("text"), str):
                parts.append(content["text"])
    if parts:
        return "\n".join(parts)
    choices = data.get("choices") or []
    if choices:
        return (choices[0].get("message") or {}).get("content") or ""
    return ""


def parse_reply(text):
    """{"line", "points"} from the model's text (it may wrap the JSON in prose or fences)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        reply = json.loads(text[start : end + 1])
    except ValueError:
        return None
    line = str(reply.get("line") or "").strip()
    points = [str(p).strip() for p in reply.get("points") or [] if str(p).strip()][:3]
    if not line and not points:
        return None
    return {"line": line, "points": points}


def ask_grok(session, ticker, company, on):
    question = f"Stock: ${ticker} ({company}). Today is {on.isoformat()}."
    since = (on - timedelta(days=7)).isoformat()
    headers = {"Authorization": f"Bearer {settings.XAI_API_KEY}"}
    messages = [{"role": "system", "content": PROMPT}, {"role": "user", "content": question}]
    attempts = [
        ("responses", {"model": settings.XAI_MODEL, "input": messages, "tools": [{"type": "x_search", "from_date": since, "to_date": on.isoformat()}]}),
        ("responses", {"model": settings.XAI_MODEL, "input": messages, "tools": [{"type": "x_search"}]}),
        # Older live-search form, in case the tool isn't available for this model.
        ("chat/completions", {"model": settings.XAI_MODEL, "messages": messages, "search_parameters": {"mode": "on", "from_date": since, "sources": [{"type": "x"}]}}),
    ]
    last_error = None
    for path, body in attempts:
        response = session.post(f"{API}/{path}", json=body, headers=headers, timeout=180)
        if response.status_code in (400, 404, 422):
            last_error = f"{response.status_code} {response.text[:300]}"
            continue
        response.raise_for_status()
        return parse_reply(_text(response.json()))
    raise RuntimeError(f"xAI refused every request form: {last_error}")


def add_x_takes(items, on):
    """Add "x_line" and "x_points" to the trending items (in place). Returns how many got some."""
    if not settings.XAI_API_KEY:
        return 0
    found = 0
    with requests.Session() as session:
        for item in items[:MAX_STOCKS]:
            try:
                take = ask_grok(session, item["ticker"], item.get("company", ""), on)
            except Exception as error:
                log.warning("X takeaways for %s failed: %s", item.get("ticker"), error)
                continue
            if take:
                item["x_line"], item["x_points"] = take["line"], take["points"]
                found += 1
    log.info("X takeaways: %d of %d trending stocks", found, min(len(items), MAX_STOCKS))
    return found
