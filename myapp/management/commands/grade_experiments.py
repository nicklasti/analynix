"""Compare grading formulas on the back-test data (see pipeline/grade_experiments.py)."""

import logging

from django.core.management.base import BaseCommand

from myapp.models import SiteFact, StockSummary
from myapp.pipeline.grade_experiments import run_experiments, summary_lines
from myapp.pipeline.track_record import cache_path

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Test other grading formulas on 2013-2019 (choose) and 2020-2026 (check)."

    def handle(self, *args, **options):
        universe = {n: (s, i) for n, s, i in StockSummary.objects.values_list("name", "sector", "industry")}
        result = run_experiments(universe, cache=cache_path())
        SiteFact.put("grade_experiments", result)
        for line in summary_lines(result):
            log.info("Grade experiments: %s", line)
            self.stdout.write(line)
