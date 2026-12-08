from django.core.management.base import BaseCommand

from myapp.page_cache import clear_pages
from myapp.pipeline.market import update_market


class Command(BaseCommand):
    help = "Refresh the economic calendar, the Fed's meetings and the AI's week-in-the-markets brief."

    def add_arguments(self, parser):
        parser.add_argument("--no-ai", action="store_true", help="Only refresh the calendar.")

    def handle(self, *args, **options):
        summary = update_market(with_ai=not options["no_ai"])
        self.stdout.write(
            self.style.SUCCESS("Market: {events} calendar events; brief from {brief}; trending {trending}.".format(**summary))
        )
        clear_pages()  # so visitors see the new data right away
