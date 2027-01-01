from django.core.management.base import BaseCommand, CommandError

from myapp.pipeline.daily_games import make_games


class Command(BaseCommand):
    help = "Make today's market connections puzzle and news trivia quiz (AI)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Redo today's puzzles.")

    def handle(self, *args, **options):
        made = make_games(force=options["force"])
        self.stdout.write(f"Games: {made}")
        if not made or False in made.values():
            raise CommandError("A daily game could not be made")  # the catch-up retries
