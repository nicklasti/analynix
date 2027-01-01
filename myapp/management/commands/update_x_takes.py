from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from myapp.models import SiteFact
from myapp.page_cache import clear_pages
from myapp.pipeline.market import today
from myapp.pipeline.x_takes import add_x_takes


class Command(BaseCommand):
    help = "Add what people on X say (via Grok) to the trending stocks in the saved market brief."

    def add_arguments(self, parser):
        parser.add_argument("--strict", action="store_true", help="Fail without a key or any result (the catch-up retries).")

    def handle(self, *args, **options):
        if not settings.XAI_API_KEY:
            if options["strict"]:
                raise CommandError("XAI_API_KEY is not set")
            self.stdout.write("XAI_API_KEY is not set; nothing to do.")
            return
        brief = SiteFact.get("market_brief", {}) or {}
        items = brief.get("trending_stocks") or []
        found = add_x_takes(items, today())
        if options["strict"] and items and not found:
            raise CommandError("No X takeaways came back")
        SiteFact.put("market_brief", brief)
        clear_pages()
        self.stdout.write(self.style.SUCCESS(f"X takeaways for {found} of {len(items)} trending stocks."))
