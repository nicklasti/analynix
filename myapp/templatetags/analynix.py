from django import template
from django.utils.html import format_html

register = template.Library()

PEER_NOTES = {
    "sector": (
        "sector",
        "Fewer than 10 stocks in this industry report this number, so the grade "
        "and median compare against the whole sector.",
    ),
    "market": (
        "all stocks",
        "Too few stocks in this industry and sector report this number, so the grade "
        "and median compare against every stock.",
    ),
}


@register.filter
def peer_note(peer_groups, metric):
    """' (sector)' after a median when the grade wasn't against the stock's own industry."""
    level = peer_groups.get(metric) if isinstance(peer_groups, dict) else None
    if level not in PEER_NOTES:
        return ""
    label, explanation = PEER_NOTES[level]
    return format_html(' <span title="{}" style="font-size: 80%; cursor: help;">({})</span>', explanation, label)


@register.filter
def dollars(value):
    """'1.79B' -> '$1.79B'; missing values -> 'N/A' (instead of '$N/A')."""
    if value in (None, "", "N/A", "default"):
        return "N/A"
    text = str(value)
    return "-$" + text[1:] if text.startswith("-") else "$" + text


@register.filter
def or_na(value):
    """None / empty / the old 'default' placeholder -> 'N/A'."""
    return "N/A" if value in (None, "", "default") else value


@register.filter
def news_date(value):
    """'2026-12-04T15:30' or '2026-12-04' -> 'Today', 'Yesterday' or 'Dec 4'."""
    from datetime import date, timedelta

    try:
        day = date.fromisoformat(str(value)[:10])
    except ValueError:
        return value
    today = date.today()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    return f"{day:%b} {day.day}"


# Company logos by ticker (free, no key). A logo that fails to load turns into a
# letter tile, so a missing one never leaves a broken image.
LOGO_URL = "https://financialmodelingprep.com/image-stock/{}.png"


@register.simple_tag
def logo_lite(ticker, size=20):
    """The same logo for long lists: no inline handler (the list's script turns a failed
    logo into a letter tile), so each row stays small."""
    ticker = str(ticker or "")
    return format_html('<img class="co-logo" src="{}" alt="" width="{}" height="{}" loading="lazy" decoding="async" referrerpolicy="no-referrer">',
                       LOGO_URL.format(ticker.replace(".", "-")), size, size)


@register.simple_tag
def logo(ticker, size=20):
    """A small company logo for `ticker`, `size` pixels square."""
    ticker = str(ticker or "")
    letter = (ticker[:1] or "?").upper()
    return format_html(
        '<img class="co-logo" src="{}" alt="" width="{}" height="{}" loading="lazy" decoding="async" '
        'referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement(\'span\'),'
        '{{className:\'co-logo co-logo-empty\',textContent:\'{}\'}}))" style="width:{}px;height:{}px">',
        LOGO_URL.format(ticker.replace(".", "-")),
        size,
        size,
        letter if letter.isalnum() else "?",
        size,
        size,
    )


@register.filter
def money(value):
    """A dollar amount in short form: 391035000000 -> '$391.04B', -5e6 -> '-$5.00M'."""
    if value in (None, ""):
        return "–"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    sign = "-" if number < 0 else ""
    number = abs(number)
    for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if number >= limit:
            return f"{sign}${number / limit:.2f}{suffix}"
    return f"{sign}${number:,.2f}"


@register.filter
def count_short(value):
    """143471087 -> '143.47M' (shares)."""
    if value in (None, ""):
        return "–"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return value
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(number) >= limit:
            return f"{number / limit:.2f}{suffix}"
    return f"{number:,.0f}"


@register.filter
def pct(value, digits=1):
    """A fraction as a percentage: 0.0796 -> '7.96%' (digits=2). None -> '–'."""
    if value in (None, ""):
        return "–"
    try:
        return f"{float(value) * 100:.{int(digits)}f}%"
    except (TypeError, ValueError):
        return value


@register.filter
def signed_percent(value):
    """A change already in percent, with its sign: 2.37 -> '+2.37%'."""
    if value in (None, ""):
        return "–"
    try:
        return f"{float(value):+.2f}%"
    except (TypeError, ValueError):
        return value


@register.filter
def signed_pct(value):
    """A change as a fraction, with its sign: 0.137 -> '+13.7%', -0.005 -> '-0.5%'."""
    if value in (None, ""):
        return "–"
    try:
        return f"{float(value) * 100:+.1f}%"
    except (TypeError, ValueError):
        return value


@register.filter
def ordinal_rank(rank, total):
    """'#12 of 5,063'."""
    if not rank:
        return ""
    return f"#{int(rank):,} of {int(total):,}"


@register.filter
def get_item(mapping, key):
    """mapping[key] in a template ('' when missing)."""
    return mapping.get(key, "") if isinstance(mapping, dict) else ""


@register.filter
def index(sequence, position):
    """sequence[position] in a template (None when out of range)."""
    try:
        return sequence[int(position)]
    except (IndexError, TypeError, ValueError, KeyError):
        return None


@register.filter
def money(value):
    """1.234e9 -> '+$1.23B', -5e8 -> '-$500M'; None -> '–'."""
    if value is None:
        return "–"
    from myapp.pipeline.formatting import human_format

    return ("+" if value >= 0 else "-") + "$" + human_format(abs(value))
