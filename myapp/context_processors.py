"""Template context shared by every page."""

from django.conf import settings
from django.templatetags.static import static

from .previews import OG_TITLES, PAGE_CARDS, PAGES


def link_preview(request):
    """The title, description and image shown when a page's link is shared."""
    site = settings.SITE_URL
    if settings.LINK_PREVIEW_STYLE == "classic":
        return {
            "og_title": "AI-Powered Stock Analytics and Screener",
            "og_image": site + static("preview.png"),
            "og_large": False,
        }
    match = getattr(request, "resolver_match", None)
    url_name = match.url_name if match else None
    card = PAGE_CARDS.get(url_name, "default")
    title = OG_TITLES.get(card, "Nixreenr")
    description = PAGES[card][1]
    image = f"{site}/preview/{card}.png?v={3 if card == 'default' else 2}"
    if url_name == "overview":
        from .models import StockSummary

        ticker = request.GET.get("text", "").strip().upper()
        stock = StockSummary.objects.filter(name=ticker).first() if ticker else None
        if stock:
            title = f"{stock.name} · {stock.company_name}" if stock.company_name else stock.name
            if stock.overall_rank:
                description = f"Stock rating {stock.overall_grade}, ranked #{stock.overall_rank:,}"
            # The grade and rank in the address make chat apps fetch a new picture when they change.
            version = f"{stock.overall_grade}-{stock.overall_rank or 0}".replace("+", "p")
            image = f"{site}/preview/stock/{stock.name}.png?v={version}"
    return {"og_title": title, "og_description": description, "og_image": image, "og_large": True}
