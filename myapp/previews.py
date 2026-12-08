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
    """The default card: just the logo, large and centred."""
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((36, 36, WIDTH - 36, HEIGHT - 36), radius=32, fill=CARD)
    logo = Image.open(ASSETS / "logo.png").convert("RGBA")
    width = 760
    logo = logo.resize((width, round(logo.height * width / logo.width)), Image.LANCZOS)
    image.paste(logo, ((WIDTH - logo.width) // 2, (HEIGHT - logo.height) // 2), logo)
    return _png(image)


def page_card(page):
    """The card for a list page (or the logo card for "default")."""
    if page not in PAGES or page == "default":
        return logo_card()
    title, subtitle, accent = PAGES[page]
    image, draw = _base(accent)
    font, title = _fit(draw, title, 104, WIDTH - 184, bold=True)
    draw.text((92, 330), title, font=font, fill=WHITE, anchor="ls")
    draw.rounded_rectangle((96, 362, 236, 372), radius=5, fill=accent)
    font, subtitle = _fit(draw, subtitle, 40, WIDTH - 184)
    draw.text((92, 440), subtitle, font=font, fill=GREY, anchor="ls")
    return _png(image)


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
PAGE_CARDS = {"rankings": "rankings", "fund_flows": "fundflows", "shortsqueeze": "shortsqueeze", "calendar": "calendar"}
OG_TITLES = {
    "rankings": "Stock Rankings · Nixreenr",
    "fundflows": "Fund Flows · Nixreenr",
    "shortsqueeze": "Short Squeeze · Nixreenr",
    "calendar": "Market Calendar · Nixreenr",
}
