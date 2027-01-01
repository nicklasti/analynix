from datetime import UTC, datetime

from django.test import SimpleTestCase

from myapp.management.commands.run_scheduler import skipped
from myapp.pipeline.movers import mover_row
from myapp.views import sparkline


class MoverRowTests(SimpleTestCase):
    def test_changes(self):
        closes = [100.0] * 20 + [80.0, 90, 95, 96, 98, 100, 110]
        row = mover_row("X", closes)
        self.assertEqual(row["day_pct"], 10.0)
        self.assertEqual(row["day_usd"], 10.0)
        self.assertEqual(row["week_pct"], round((110 / 90 - 1) * 100, 2))
        self.assertEqual(row["month_usd"], 10.0)
        self.assertEqual(len(row["spark"]), 6)

    def test_short_history(self):
        self.assertIsNone(mover_row("X", [5.0]))
        self.assertNotIn("month_pct", mover_row("X", [5.0, 6.0]))


class SparklineTests(SimpleTestCase):
    def test_colour(self):
        self.assertIn("#5cb85c", sparkline([1, 2, 3]))
        self.assertIn("#d9534f", sparkline([3, 2, 1]))
        self.assertEqual(sparkline([1]), "")


class SkipTests(SimpleTestCase):
    def test_only_new_year(self):
        self.assertTrue(skipped(datetime(2027, 1, 2, 6, 0, tzinfo=UTC), ("update_all",)))
        self.assertTrue(skipped(datetime(2027, 1, 1, 22, 30, tzinfo=UTC), ("update_prices",)))
        self.assertFalse(skipped(datetime(2027, 1, 9, 6, 0, tzinfo=UTC), ("update_all",)))
        self.assertFalse(skipped(datetime(2027, 1, 4, 22, 30, tzinfo=UTC), ("update_prices",)))


class XTakeTests(SimpleTestCase):
    def test_parse(self):
        from myapp.pipeline.x_takes import _text, parse_reply

        text = 'Here you go:\n```json\n{"line": "Talk of a new deal.", "points": ["A", "B", "C", "D"]}\n```'
        self.assertEqual(parse_reply(text), {"line": "Talk of a new deal.", "points": ["A", "B", "C"]})
        self.assertIsNone(parse_reply('{"line": "", "points": []}'))
        self.assertIsNone(parse_reply("nothing"))
        data = {"output": [{"type": "x_search_call"}, {"type": "message", "content": [{"type": "output_text", "text": "hi"}]}]}
        self.assertEqual(_text(data), "hi")
        self.assertEqual(_text({"choices": [{"message": {"content": "yo"}}]}), "yo")
