from django.core.management.base import BaseCommand, CommandError

from myapp.pipeline.daily_games import make_games


class Command(BaseCommand):
    help = "Make today's market connections puzzle and news trivia quiz (AI)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Redo today's puzzles.")
        parser.add_argument("--only", choices=("connections", "trivia"), help="Make just this game.")
        parser.add_argument("--fix-tickers", action="store_true", help="Only add missing tickers to today's trivia.")

    def handle(self, *args, **options):
        if options["fix_tickers"]:
            from myapp.page_cache import clear_pages
            from myapp.pipeline.daily_games import fix_trivia_tickers

            if not fix_trivia_tickers():
                raise CommandError("No quiz to fix")
            clear_pages()
            self.stdout.write("Tickers added to today's trivia")
            return
        made = make_games(force=options["force"], only=options.get("only"))
        self.stdout.write(f"Games: {made}")
        if not made or False in made.values():
            raise CommandError("A daily game could not be made")  # the catch-up retries
        from myapp.page_cache import clear_pages

        clear_pages()  # so the new puzzles show right away
