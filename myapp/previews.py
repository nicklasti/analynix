"""Link preview images: the picture a chat app or social site shows for a shared link.

Each list page has its own card (the page name in the page's colour), and each stock
page gets one with its ticker, company, grade and rank. Everything else uses the
default card. Set settings.LINK_PREVIEW_STYLE = "classic" to go back to the old
screenshot (static/preview.png) for every page.
"""

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).with_name("preview_assets")
WIDTH, HEIGHT = 1200, 630

BACKGROUND = "#1f2d35"
CARD = "#293b45"
WHITE = "#ffffff"
GREY = "#b3c5d2"

# The colours of the menu buttons on the site.
PAGES = {
    "default": ("Nixreenr", "Grades and rankings for every U.S.-listed stock", "#7c9cec"),
    "rankings": ("Stock Rankings", "Every U.S.-listed stock, ranked by grade", "#5cb85c"),
    "fundflows": ("Fund Flows", "What institutions are buying and selling", "#f0ad4e"),
    "shortsqueeze": ("Short Squeeze", "The most shorted stocks by days to cover", "#d9534f"),
    "calendar": ("Market Calendar", "Fed meetings, economic reports and earnings", "#b98cf5"),
    "spotlight": ("Spotlight", "The stocks getting the most love and hate", "#f58cc4"),
    "movers": ("Biggest Movers", "Top gainers and losers by day, week and month", "#4fd1b5"),
    "leaders": ("Leaders", "The best and worst graded sectors and industries", "#b5e35c"),
    "trackrecord": ("Track Record", "How the grades have done against the market", "#5bc0de"),
    "games": ("Games", "Daily market puzzles and arcade games", "#f1c40f"),
    "word": ("Word", "Guess the market word in 6 tries", "#f1c40f"),
    "categories": ("Categories", "Find the 4 hidden groups of 4", "#f1c40f"),
    "trivia": ("Trivia", "10 timed questions on markets and the news", "#f1c40f"),
    "candle": ("Candle", "Keep the price flying. Don't get delisted", "#f1c40f"),
    "bullrun": ("Bull Run", "Outrun the bear and grab green candles", "#f1c40f"),
    "bearmarket": ("Bear Market", "5 minute team deathmatch against the bears", "#f1c40f"),
}

# The grade button colours on the site (A green, B orange, C yellow, D and F red).
GRADE_COLOURS = {"A": "#5cb85c", "B": "#f0ad4e", "C": "#f1da55", "D": "#d9534f", "F": "#d9534f"}


@lru_cache(maxsize=None)
def _font(size, bold=False):
    return ImageFont.truetype(str(ASSETS / ("Inter-Bold.otf" if bold else "Inter-Regular.otf")), size)


@lru_cache(maxsize=1)
def _logo():
    logo = Image.open(ASSETS / "logo.png").convert("RGBA")
    height = 84
    return logo.resize((round(logo.width * height / logo.height), height), Image.LANCZOS)


def _fit(draw, text, size, max_width, bold=False, smallest=28):
    """The largest font (down to `smallest`) that fits `text` in `max_width`, and the
    text, shortened with an ellipsis if even the smallest font doesn't fit."""
    while size > smallest and draw.textlength(text, font=_font(size, bold)) > max_width:
        size -= 2
    font = _font(size, bold)
    if draw.textlength(text, font=font) > max_width:
        while text and draw.textlength(text + "…", font=font) > max_width:
            text = text[:-1]
        text = text.rstrip() + "…"
    return font, text


def _base(accent):
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((36, 36, WIDTH - 36, HEIGHT - 36), radius=32, fill=CARD)
    draw.rounded_rectangle((36, 36, 50, HEIGHT - 36), radius=7, fill=accent)  # accent edge
    image.paste(_logo(), (88, 72), _logo())
    draw.text((WIDTH - 92, HEIGHT - 84), "nixreenr.com", font=_font(28), fill=GREY, anchor="rs")
    return image, draw


def _png(image):
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def logo_card():
    """The default card: the logo above screenshots of the site (a fixed picture,
    made with .github/make_default_preview.py)."""
    return (ASSETS / "default.png").read_bytes()


def page_card(page):
    """The card for a list page (or the logo card for "default")."""
    if page not in PAGES or page == "default":
        return logo_card()
    title, subtitle, accent = PAGES[page]
    image, draw = _base(accent)
    art = ART.get(page)
    text_width = WIDTH - 184 - (ART_SIZE + 64 if art else 0)
    font, title = _fit(draw, title, 104, text_width, bold=True)
    draw.text((92, 330), title, font=font, fill=WHITE, anchor="ls")
    draw.rounded_rectangle((96, 362, 236, 372), radius=5, fill=accent)
    if art:
        lines = _wrap(draw, subtitle, _font(38), text_width)[:2]
        for n, line in enumerate(lines):
            draw.text((92, 438 + n * 52), line, font=_font(38), fill=GREY, anchor="ls")
        picture = _art(art, accent)
        image.paste(picture, (WIDTH - 92 - ART_SIZE, (HEIGHT - ART_SIZE) // 2 - 6), picture)
    else:
        font, subtitle = _fit(draw, subtitle, 40, text_width)
        draw.text((92, 440), subtitle, font=font, fill=GREY, anchor="ls")
    return _png(image)


def _wrap(draw, text, font, width):
    lines, line = [], ""
    for word in text.split():
        test = f"{line} {word}".strip()
        if line and draw.textlength(test, font=font) > width:
            lines.append(line)
            line = word
        else:
            line = test
    return lines + [line] if line else lines


# ---- small drawings for the right side of some cards ----
# Each draws on a square canvas N x N (drawn big, then shrunk, for smooth edges).
ART_SIZE = 340
GREEN, RED, YELLOW, BLUE, PURPLE = "#5cb85c", "#d9534f", "#f1c40f", "#7fb2f0", "#c7a4f7"
DARK, MID, LINE = "#1f2d35", "#3a4a54", "#5a6f7c"


def _art(draw_fn, accent):
    scale = 3
    n = ART_SIZE * scale
    layer = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer), n, accent)
    return layer.resize((ART_SIZE, ART_SIZE), Image.LANCZOS)


def _candle(d, x, top, bottom, body_top, body_bottom, colour, width):
    d.line((x, top, x, bottom), fill=colour, width=max(2, width // 6))
    d.rectangle((x - width / 2, body_top, x + width / 2, body_bottom), fill=colour)


def _heart(d, cx, cy, r, colour, outline=None):
    d.ellipse((cx - r, cy - r * 0.9, cx, cy + r * 0.1), fill=colour, outline=outline)
    d.ellipse((cx, cy - r * 0.9, cx + r, cy + r * 0.1), fill=colour, outline=outline)
    d.polygon([(cx - r * 0.97, cy - r * 0.25), (cx + r * 0.97, cy - r * 0.25), (cx, cy + r * 1.05)], fill=colour)


def _skull(d, cx, cy, r, colour):
    d.ellipse((cx - r, cy - r, cx + r, cy + r * 0.8), fill=colour)
    d.rounded_rectangle((cx - r * 0.55, cy + r * 0.4, cx + r * 0.55, cy + r * 1.05), radius=r * 0.15, fill=colour)
    for side in (-1, 1):
        d.ellipse((cx + side * r * 0.42 - r * 0.24, cy - r * 0.15, cx + side * r * 0.42 + r * 0.24, cy + r * 0.3), fill=DARK)
    d.polygon([(cx, cy + r * 0.3), (cx - r * 0.1, cy + r * 0.5), (cx + r * 0.1, cy + r * 0.5)], fill=DARK)
    for k in (-1, 0, 1):
        d.line((cx + k * r * 0.2, cy + r * 0.7, cx + k * r * 0.2, cy + r * 1.05), fill=DARK, width=max(3, int(r * 0.06)))


def _bear_head(d, cx, cy, r):
    fur = "#3a2a1f"
    for side in (-1, 1):
        d.ellipse((cx + side * r * 0.72 - r * 0.32, cy - r * 0.95, cx + side * r * 0.72 + r * 0.32, cy - r * 0.31), fill=fur)
    d.ellipse((cx - r, cy - r * 0.85, cx + r, cy + r * 0.85), fill=fur)
    d.ellipse((cx - r * 0.42, cy + r * 0.05, cx + r * 0.42, cy + r * 0.6), fill="#5a4636")
    d.ellipse((cx - r * 0.16, cy + r * 0.08, cx + r * 0.16, cy + r * 0.28), fill="#120b08")
    for side in (-1, 1):
        d.ellipse((cx + side * r * 0.38 - r * 0.1, cy - r * 0.3, cx + side * r * 0.38 + r * 0.1, cy - r * 0.1), fill="#ff5a52")


def _bull_back(d, cx, cy, r):
    d.ellipse((cx - r, cy - r * 0.7, cx + r, cy + r * 0.7), fill="#3d2518")
    d.ellipse((cx - r * 0.7, cy - r * 0.6, cx + r * 0.7, cy + r * 0.4), fill="#4a2d1d")
    for side in (-1, 1):
        d.rectangle((cx + side * r * 0.55 - r * 0.15, cy + r * 0.4, cx + side * r * 0.55 + r * 0.15, cy + r * 1.05), fill="#24160f")
    hy = cy - r * 0.8
    d.ellipse((cx - r * 0.36, hy - r * 0.26, cx + r * 0.36, hy + r * 0.26), fill="#2f1c12")
    w = max(4, int(r * 0.11))
    for side in (-1, 1):
        d.line([(cx + side * r * 0.25, hy - r * 0.05), (cx + side * r * 0.62, hy - r * 0.1), (cx + side * r * 0.66, hy - r * 0.5)], fill="#e9dcc3", width=w, joint="curve")


def art_games(d, n, accent):
    icons = [art_word, art_categories, art_trivia, art_candle, art_bullrun, art_bearmarket]
    cell = n // 3 - n // 30
    for i, fn in enumerate(icons):
        sub = Image.new("RGBA", (n, n), (0, 0, 0, 0))
        fn(ImageDraw.Draw(sub), n, accent)
        sub = sub.resize((cell, cell), Image.LANCZOS)
        x = (i % 3) * (n // 3) + n // 60
        y = n // 6 + (i // 3) * (n // 3 + n // 40)
        d._image.paste(sub, (x, y), sub)


def art_word(d, n, accent):
    rows = [("BEARS", "xxyx."), ("BULLS", "ggggg")]
    tile, gap = n * 0.17, n * 0.025
    total = 5 * tile + 4 * gap
    x0, y0 = (n - total) / 2, n * 0.28
    colours = {"g": GREEN, "y": "#c9a227", "x": MID, ".": MID}
    for r, (word, marks) in enumerate(rows):
        for c, letter in enumerate(word):
            x, y = x0 + c * (tile + gap), y0 + r * (tile + gap * 2)
            d.rounded_rectangle((x, y, x + tile, y + tile), radius=tile * 0.14, fill=colours[marks[c]])
            d.text((x + tile / 2, y + tile / 2 + tile * 0.03), letter, font=_font(int(tile * 0.62), True), fill=WHITE, anchor="mm")


def art_categories(d, n, accent):
    colours = [YELLOW, "#6fcf7f", BLUE, PURPLE]
    tile, gap = n * 0.2, n * 0.03
    total = 4 * tile + 3 * gap
    x0 = (n - total) / 2
    for r in range(4):
        for c in range(4):
            x, y = x0 + c * (tile + gap), x0 + r * (tile + gap)
            d.rounded_rectangle((x, y, x + tile, y + tile), radius=tile * 0.16, fill=colours[r] if r < 2 else MID)
    # The bottom two rows still unsolved.
    for r in (2, 3):
        for c in range(4):
            x, y = x0 + c * (tile + gap), x0 + r * (tile + gap)
            d.rounded_rectangle((x + tile * 0.25, y + tile * 0.44, x + tile * 0.75, y + tile * 0.56), radius=tile * 0.05, fill=LINE)


def art_trivia(d, n, accent):
    r = n * 0.2
    d.ellipse((n / 2 - r, n * 0.1, n / 2 + r, n * 0.1 + 2 * r), fill="#7c9cec")
    d.text((n / 2, n * 0.1 + r + r * 0.05), "?", font=_font(int(r * 1.35), True), fill=DARK, anchor="mm")
    for i, letter in enumerate("ABCD"):
        y = n * 0.56 + i * n * 0.105
        right = i == 2
        d.rounded_rectangle((n * 0.12, y, n * 0.88, y + n * 0.085), radius=n * 0.04, fill=GREEN if right else MID)
        d.text((n * 0.17, y + n * 0.044), letter, font=_font(int(n * 0.05), True), fill=WHITE, anchor="lm")
        d.rounded_rectangle((n * 0.25, y + n * 0.035, n * (0.5 + 0.08 * i), y + n * 0.05), radius=n * 0.008, fill=WHITE if right else LINE)


def art_candle(d, n, accent):
    d.rounded_rectangle((0, 0, n, n), radius=n * 0.08, fill="#1c2a31")
    for x0, top, bottom in ((n * 0.56, n * 0.34, n * 0.68), (n * 0.86, n * 0.22, n * 0.55)):
        d.rectangle((x0 - n * 0.065, 0, x0 + n * 0.065, top), fill="#05080a")
        d.rectangle((x0 - n * 0.065, bottom, x0 + n * 0.065, n), fill="#05080a")
    pts = [(n * 0.02, n * 0.62), (n * 0.1, n * 0.58), (n * 0.16, n * 0.64), (n * 0.22, n * 0.55), (n * 0.28, n * 0.48), (n * 0.34, n * 0.52), (n * 0.38, n * 0.5)]
    for a, b in zip(pts, pts[1:]):
        d.line((a, b), fill=GREEN if b[1] < a[1] else RED, width=int(n * 0.018))
    _candle(d, n * 0.4, n * 0.38, n * 0.6, n * 0.44, n * 0.54, GREEN, int(n * 0.06))


def art_bullrun(d, n, accent):
    d.rounded_rectangle((0, 0, n, n), radius=n * 0.08, fill="#1c2a31")
    d.polygon([(n * 0.44, n * 0.3), (n * 0.56, n * 0.3), (n * 1.0, n), (0, n)], fill="#2a3840")
    for lx in (-1, 1):
        d.line((n / 2 + lx * n * 0.02, n * 0.32, n / 2 + lx * n * 0.17, n), fill="#5a6f7c", width=int(n * 0.008))
    for i, (x, y, s) in enumerate(((0.47, 0.38, 0.03), (0.5, 0.45, 0.04), (0.53, 0.54, 0.055))):
        _candle(d, n * x, n * (y - s * 1.2), n * (y + s * 1.2), n * (y - s * 0.6), n * (y + s * 0.6), GREEN, int(n * s * 0.6))
    _bull_back(d, n * 0.5, n * 0.7, n * 0.19)
    _bear_head(d, n * 0.5, n * 1.02, n * 0.22)


def art_bearmarket(d, n, accent):
    d.rounded_rectangle((0, 0, n, n), radius=n * 0.08, fill="#263640")
    _bear_head(d, n / 2, n * 0.52, n * 0.27)
    r = n * 0.36
    w = int(n * 0.018)
    d.ellipse((n / 2 - r, n / 2 - r, n / 2 + r, n / 2 + r), outline=RED, width=w)
    for a, b in (((n / 2, n * 0.06), (n / 2, n * 0.24)), ((n / 2, n * 0.76), (n / 2, n * 0.94)), ((n * 0.06, n / 2), (n * 0.24, n / 2)), ((n * 0.76, n / 2), (n * 0.94, n / 2))):
        d.line((a, b), fill=RED, width=w)


def art_spotlight(d, n, accent):
    r = n * 0.2
    _heart(d, n * 0.3, n * 0.45, r, accent)
    _skull(d, n * 0.72, n * 0.42, r * 0.9, RED)
    d.text((n * 0.3, n * 0.78), "love", font=_font(int(n * 0.07), True), fill=WHITE, anchor="mm")
    d.text((n * 0.72, n * 0.78), "hate", font=_font(int(n * 0.07), True), fill=WHITE, anchor="mm")


def art_movers(d, n, accent):
    bars = [(0.5, 0.62, 1), (0.46, 0.56, 1), (0.52, 0.6, 0), (0.4, 0.5, 1), (0.34, 0.44, 1), (0.38, 0.47, 0), (0.24, 0.36, 1), (0.18, 0.3, 1)]
    w = n / (len(bars) + 1)
    for i, (top, bottom, up) in enumerate(bars):
        x = w * (i + 1)
        _candle(d, x, n * (top - 0.08), n * (bottom + 0.08), n * top, n * bottom, GREEN if up else RED, int(w * 0.55))
    d.line((n * 0.06, n * 0.86, n * 0.94, n * 0.86), fill=LINE, width=int(n * 0.008))


def art_leaders(d, n, accent):
    rows = [("A+", GREEN, 0.92), ("A", GREEN, 0.78), ("B", "#f0ad4e", 0.6), ("C", "#f1da55", 0.44), ("F", RED, 0.24)]
    h = n * 0.12
    for i, (grade, colour, width) in enumerate(rows):
        y = n * 0.14 + i * (h + n * 0.045)
        d.rounded_rectangle((n * 0.02, y, n * 0.2, y + h), radius=h * 0.2, fill=colour)
        d.text((n * 0.11, y + h / 2), grade, font=_font(int(h * 0.55), True), fill=DARK if grade == "C" else WHITE, anchor="mm")
        d.rounded_rectangle((n * 0.25, y + h * 0.28, n * 0.25 + n * 0.72 * width, y + h * 0.72), radius=h * 0.2, fill=MID)


def art_trackrecord(d, n, accent):
    left, right, top, bottom = n * 0.06, n * 0.96, n * 0.12, n * 0.82
    for k in range(5):
        y = top + (bottom - top) * k / 4
        d.line((left, y, right, y), fill=MID, width=int(n * 0.004))
    market = [0.7, 0.66, 0.68, 0.6, 0.62, 0.55, 0.57, 0.5, 0.52, 0.46]
    grades = [0.7, 0.62, 0.6, 0.5, 0.48, 0.38, 0.36, 0.26, 0.24, 0.14]
    for series, colour in ((market, LINE), (grades, GREEN)):
        pts = [(left + (right - left) * i / (len(series) - 1), top + (bottom - top) * (v - 0.1) / 0.7) for i, v in enumerate(series)]
        d.line(pts, fill=colour, width=int(n * 0.02), joint="curve")
    d.rounded_rectangle((left, n * 0.87, left + n * 0.1, n * 0.95), radius=n * 0.02, fill=GREEN)
    d.text((left + n * 0.05, n * 0.91), "A", font=_font(int(n * 0.05), True), fill=WHITE, anchor="mm")
    d.text((left + n * 0.14, n * 0.91), "grades", font=_font(int(n * 0.05)), fill=WHITE, anchor="lm")
    d.line((n * 0.52, n * 0.91, n * 0.6, n * 0.91), fill=LINE, width=int(n * 0.02))
    d.text((n * 0.63, n * 0.91), "S&P 500", font=_font(int(n * 0.05)), fill=WHITE, anchor="lm")


ART = {
    "spotlight": art_spotlight, "movers": art_movers, "leaders": art_leaders, "trackrecord": art_trackrecord,
    "games": art_games, "word": art_word, "categories": art_categories, "trivia": art_trivia,
    "candle": art_candle, "bullrun": art_bullrun, "bearmarket": art_bearmarket,
}


def stock_card(ticker, company, industry, grade, rank=None, total=None):
    """The card for one stock: ticker, company, industry, grade and rank."""
    colour = GRADE_COLOURS.get((grade or "")[:1])
    image, draw = _base(colour or "#7c9cec")
    text_width = WIDTH - 184 - (300 if colour else 0)

    font, ticker = _fit(draw, ticker, 120, text_width, bold=True, smallest=60)
    draw.text((92, 300), ticker, font=font, fill=WHITE, anchor="ls")
    font, company = _fit(draw, company or "", 44, text_width, smallest=36)
    draw.text((92, 372), company, font=font, fill=WHITE, anchor="ls")
    font, industry = _fit(draw, industry or "", 32, text_width)
    draw.text((92, 424), industry, font=font, fill=GREY, anchor="ls")
    if rank and total:
        draw.text((92, 500), f"Ranked #{rank:,} of {total:,}", font=_font(34, True), fill=GREY, anchor="ls")

    if colour:
        box = (WIDTH - 92 - 240, 170, WIDTH - 92, 410)
        draw.rounded_rectangle(box, radius=36, fill=colour)
        centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2 + 4)
        draw.text(centre, grade, font=_font(112 if len(grade) == 1 else 100, True), fill=BACKGROUND if grade[0] == "C" else WHITE, anchor="mm")
        draw.text((centre[0], box[3] + 44), "Stock rating", font=_font(28), fill=GREY, anchor="mm")
    return _png(image)


# Which card each page shares (by URL name); stock pages get their own.
PAGE_CARDS = {
    "rankings": "rankings", "fund_flows": "fundflows", "shortsqueeze": "shortsqueeze", "calendar": "calendar",
    "spotlight": "spotlight", "movers": "movers", "leaders": "leaders", "track_record": "trackrecord", "games": "games",
    "word_game": "word", "connections_game": "categories", "trivia_game": "trivia", "candle_game": "candle",
    "bullrun_game": "bullrun", "bearmarket_game": "bearmarket",
}
OG_TITLES = {
    "rankings": "Stock Rankings · Nixreenr",
    "fundflows": "Fund Flows · Nixreenr",
    "shortsqueeze": "Short Squeeze · Nixreenr",
    "calendar": "Market Calendar · Nixreenr",
    "spotlight": "Spotlight · Nixreenr",
    "movers": "Biggest Movers · Nixreenr",
    "leaders": "Leaders · Nixreenr",
    "trackrecord": "Track Record · Nixreenr",
    "games": "Games · Nixreenr",
    "word": "Word · Nixreenr Games",
    "categories": "Categories · Nixreenr Games",
    "trivia": "Trivia · Nixreenr Games",
    "candle": "Candle · Nixreenr Games",
    "bullrun": "Bull Run · Nixreenr Games",
    "bearmarket": "Bear Market · Nixreenr Games",
}
