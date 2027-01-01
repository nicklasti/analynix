from django.core.management.base import BaseCommand

from myapp.page_cache import clear_pages
from myapp.pipeline.movers import update_movers


class Command(BaseCommand):
    help = "Work out each rated stock's day/week/month move for the Biggest Movers list."

    def handle(self, *args, **options):
        count = update_movers()
        self.stdout.write(self.style.SUCCESS(f"Movers: {count} stocks."))
        clear_pages()
