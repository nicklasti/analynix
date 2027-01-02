import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from myapp.games import ANSWERS, puzzle_number, word_for
from myapp.models import StockSummary


class WordTests(SimpleTestCase):
    def test_daily_word(self):
        self.assertEqual(puzzle_number(date(2027, 1, 1)), 1)
        self.assertEqual(word_for(date(2027, 1, 5)), word_for(date(2027, 1, 5)))
        days = {word_for(date(2027, 1, 1) + __import__("datetime").timedelta(days=n)) for n in range(len(ANSWERS))}
        self.assertEqual(len(days), len(ANSWERS))  # no repeats until the list runs out

    def test_answers_are_valid_guesses(self):
        words = set((Path(settings.BASE_DIR) / "static/games/words5.txt").read_text().split())
        self.assertFalse([w for w in ANSWERS if len(w) != 5 or w not in words])


class SpotlightTests(TestCase):
    def test_picks(self):
        from myapp.pipeline import market

        reply = {"loved": [{"ticker": "AAA", "why": "Beat."}, {"ticker": "ZZZ", "why": "Not a candidate."}], "hated": [{"ticker": "AAA", "why": "dup"}, {"ticker": "BBB", "why": "Missed."}]}
        client = mock.Mock()
        client.chat.completions.create.return_value = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(reply)))])
        candidates = [{"ticker": "AAA", "company": "A Co"}, {"ticker": "BBB", "company": "B Co"}]
        with mock.patch.object(market, "spotlight_candidates", return_value=candidates):
            lists = market.write_spotlight(client, "m", date(2027, 1, 1))
        self.assertEqual([p["ticker"] for p in lists["loved"]], ["AAA"])
        self.assertEqual([p["ticker"] for p in lists["hated"]], ["BBB"])


class LeadersTests(TestCase):
    def test_top_and_bottom(self):
        for name, rank in (("A", 1), ("B", 2), ("C", 3)):
            StockSummary.objects.create(name=name, industry="Widgets", sector="Tech", overall_rank=rank, industry_rank=rank, industry_count=3, overall_grade="B")
        top = self.client.get("/leaders", HTTP_HOST="localhost").content.decode()
        bottom = self.client.get("/leaders?side=bottom", HTTP_HOST="localhost").content.decode()
        self.assertIn("text=A", top)
        self.assertNotIn("text=C", top)
        self.assertIn("text=C", bottom)


class DailyGameTests(SimpleTestCase):
    def test_connections_checks(self):
        from myapp.pipeline.daily_games import clean_connections

        letters = "ABCDEFGHIJKLMNOP"
        good = {"groups": [{"title": f"G{i}", "words": [f"word {letters[i * 4 + j]}".lower() for j in range(4)]} for i in range(4)]}
        self.assertEqual(len(clean_connections(good)), 4)
        self.assertEqual(clean_connections(good)[0]["words"][0], "word a")
        made_up = json.loads(json.dumps(good))
        made_up["groups"][2]["words"][0] = "CRASH08"
        self.assertIsNone(clean_connections(made_up))
        dup = json.loads(json.dumps(good))
        dup["groups"][1]["words"][0] = "word a"
        self.assertIsNone(clean_connections(dup))
        self.assertIsNone(clean_connections({"groups": good["groups"][:3]}))

    def test_trivia_checks(self):
        from myapp.pipeline.daily_games import clean_trivia

        q = {"q": "Who?", "options": ["a", "b", "c", "d"], "answer": 2, "why": "Because."}
        self.assertEqual(len(clean_trivia({"questions": [q] * 10})), 10)
        self.assertIsNone(clean_trivia({"questions": [q] * 5}))
        bad = dict(q, answer=4)
        self.assertIsNone(clean_trivia({"questions": [bad] * 10}))


class EbitdaTests(SimpleTestCase):
    def test_growth_from_statements(self):
        from myapp.grading import ebitda_growth_from

        table = lambda values: {"income": {"rows": [{"label": "EBITDA", "values": values}]}}
        self.assertAlmostEqual(ebitda_growth_from(table([80, 100, 125])), 0.25)
        self.assertAlmostEqual(ebitda_growth_from(table([100, 150, None])), 0.5)  # blank latest year skipped
        self.assertIsNone(ebitda_growth_from(table([-10, 20])))  # off a loss
        self.assertIsNone(ebitda_growth_from(table([20])))
        self.assertIsNone(ebitda_growth_from({}))


class LoveScoreTests(TestCase):
    def test_scale_and_heart(self):
        from myapp.views import heart, love_scores

        brief = {"loved": [{"ticker": "A", "strength": 9, "buzz": 8}, {"ticker": "B", "strength": 3, "buzz": 1}],
                 "hated": [{"ticker": "C", "strength": 8, "buzz": 6}]}
        love = love_scores(brief)
        self.assertEqual(round(love["A"], 2), 1.0)
        self.assertEqual(round(love["C"], 2), 0.04)
        self.assertTrue(love["C"] < love["B"] < love["A"])
        self.assertIn("clip-path", heart(0.5, "A"))
        self.assertEqual(love_scores({}), {})


class ShuffleTests(TestCase):
    def test_answer_follows_its_option(self):
        from myapp.pipeline.daily_games import shuffle_options

        qs = [{"q": f"question {n}", "options": ["right", "b", "c", "d"], "answer": 0, "why": ""} for n in range(20)]
        out = shuffle_options(qs)
        self.assertTrue(all(q["options"][q["answer"]] == "right" for q in out))
        self.assertGreater(len({q["answer"] for q in out}), 1)
        # Spread out: no letter more than 3 times in a 10-question quiz.
        for _ in range(20):
            spots = [q["answer"] for q in shuffle_options(qs[:10])]
            self.assertLessEqual(max(spots.count(n) for n in range(4)), 3)


class RankingSortTests(TestCase):
    def test_tap_order(self):
        from myapp.views import ranking_sorts, tapped

        chain = tapped([], "quality")
        self.assertEqual(chain, [("quality", "asc")])
        chain = tapped(chain, "perf")
        self.assertEqual(chain, [("quality", "asc"), ("perf", "asc")])
        self.assertEqual(tapped(chain, "quality"), [("quality", "desc"), ("perf", "asc")])
        self.assertEqual(tapped([("quality", "desc"), ("perf", "asc")], "quality"), [("perf", "asc")])
        # A column that can't tie stays last; a new one goes ahead of it.
        chain = tapped([("cap", "desc")], "quality")
        self.assertEqual(chain, [("quality", "asc"), ("cap", "desc")])
        self.assertEqual(ranking_sorts({"by": "quality.asc,perf.desc,bogus.asc"}), [("quality", "asc"), ("perf", "desc")])
        self.assertEqual(ranking_sorts({"sort": "worst"}), [("rank", "desc")])


class ArcadePageTests(TestCase):
    def test_pages_load(self):
        for url, text in (("/bullrun", "bull run"), ("/bearmarket", "bear market"), ("/candle", "candle")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, url)
            self.assertContains(response, text)
        games = self.client.get("/games")
        self.assertContains(games, "bull run")
        self.assertContains(games, "bear market")
