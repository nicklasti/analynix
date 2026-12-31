import random
from datetime import date
from unittest import mock

from django.test import SimpleTestCase, TestCase

from myapp.models import GradeSnapshot, SiteFact, StockInfo, StockSummary
from myapp.pipeline import backtest, track_record


class DateTests(SimpleTestCase):
    def test_month_ends_and_public_quarters(self):
        self.assertEqual(backtest.month_ends(date(2019, 11, 5), date(2020, 2, 29)),
                         [date(2019, 11, 30), date(2019, 12, 31), date(2020, 1, 31), date(2020, 2, 29)])
        # Q3 ends 9/30, public 45 days later (11/14); Q4 needs 75 days (3/15).
        self.assertEqual(backtest.latest_quarter(date(2019, 11, 30)), (2019, 3))
        self.assertEqual(backtest.latest_quarter(date(2020, 2, 29)), (2019, 3))
        self.assertEqual(backtest.latest_quarter(date(2020, 3, 31)), (2019, 4))
        self.assertEqual(backtest.previous(2020, 1, 4), (2019, 1))

    def test_trailing_needs_four_quarters(self):
        series = {(2019, q): {1: 10.0} for q in (1, 2, 3, 4)}
        self.assertEqual(backtest.trailing(series, 1, 2019, 4), 40.0)
        self.assertIsNone(backtest.trailing(series, 1, 2020, 1))

    def test_fourth_quarter_from_the_annual_number(self):
        def frame(session, taxonomy, tag, unit, period, wanted=None):
            if tag == "Revenues":
                return {7: 100.0} if period == "CY2019" else ({7: 20.0} if period in ("CY2019Q1", "CY2019Q2", "CY2019Q3") else {})
            return {}
        with mock.patch.object(backtest, "FIRST_YEAR", 2019), mock.patch.object(backtest, "_frame", side_effect=frame):
            data = backtest.fetch_fundamentals(2019)
        self.assertEqual(data["revenue"][2019, 4][7], 40.0)

    def test_split_adjusted_shares(self):
        self.assertEqual(backtest.split_factor_after({date(2020, 8, 31): 4.0}, date(2020, 6, 30)), 4.0)
        self.assertEqual(backtest.split_factor_after({date(2020, 8, 31): 4.0}, date(2020, 9, 30)), 1.0)


def fake_market(stocks=300, years=(2010, 2016)):
    """Companies whose margins and growth differ; better ones rise faster."""
    rng = random.Random(4)
    universe, ciks, prices = {}, {}, {}
    fundamentals = {"revenue": {}, "income": {}, "equity": {}, "shares": {}, "gross": {}, "assets": {}}
    quarters = [(y, q) for y in range(years[0], years[1] + 1) for q in (1, 2, 3, 4)]
    months = backtest.month_ends(date(years[0], 1, 1), date(years[1], 12, 31))
    for n in range(stocks):
        ticker, cik = f"T{n}", 1000 + n
        quality = rng.random()
        universe[ticker] = ("Tech", f"Industry {n % 5}")
        ciks[ticker] = cik
        revenue = 1e9 * (0.5 + rng.random())
        for y, q in quarters:
            revenue *= 1 + 0.03 * quality
            fundamentals["revenue"].setdefault((y, q), {})[cik] = revenue
            fundamentals["income"].setdefault((y, q), {})[cik] = revenue * (0.25 * quality - 0.05)
            fundamentals["equity"].setdefault((y, q), {})[cik] = revenue * 2
            fundamentals["shares"].setdefault((y, q), {})[cik] = 1e8
            fundamentals["gross"].setdefault((y, q), {})[cik] = revenue * (0.2 + 0.4 * quality)
            fundamentals["assets"].setdefault((y, q), {})[cik] = revenue * 3
        close, total, value = {}, {}, 20.0
        for month in months:
            value *= 1 + 0.01 * quality - 0.004 + rng.gauss(0, 0.03)
            close[month] = total[month] = value
        prices[ticker] = {"close": close, "total": total, "splits": {}}
    for ticker in backtest.BENCHMARKS:
        series = {m: 100 * 1.006 ** i for i, m in enumerate(months)}
        prices[ticker] = {"close": series, "total": series, "splits": {}}
    return universe, ciks, fundamentals, prices


class BacktestTests(SimpleTestCase):
    def test_better_companies_score_higher_and_the_stats_see_it(self):
        universe, ciks, fundamentals, prices = fake_market()
        months = backtest.month_ends(date(2013, 1, 1), date(2016, 11, 30))
        history = backtest.grade_history(universe, ciks, fundamentals, prices, months)
        result = backtest.summarise(history, {t: prices[t] for t in backtest.BENCHMARKS})
        self.assertEqual(result["start"], "2013-02-28")
        self.assertGreater(result["stats"]["A"]["cagr"], result["stats"]["F"]["cagr"])
        overall = result["regression"]["overall"]
        self.assertGreater(overall["ic"], 0)
        self.assertGreater(overall["spread_annual"], 0)
        self.assertLess(overall["spread_p"], 0.05)
        self.assertEqual(len(result["curves"]["SPY"]), len(result["months"]))

    def test_small_companies_left_out(self):
        universe, ciks, fundamentals, prices = fake_market(stocks=5)
        for (y, q), shares in fundamentals["shares"].items():
            shares["1000"] = 1  # unused key; T0 gets tiny shares below
        fundamentals["shares"] = {k: {**v, 1000: 10.0} for k, v in fundamentals["shares"].items()}
        stocks, caps = backtest.month_inputs(date(2014, 6, 30), universe, ciks, fundamentals, prices)
        self.assertNotIn("T0", caps)
        self.assertIn("T1", caps)


class LiveRecordTests(TestCase):
    def test_snapshots_to_returns(self):
        for day, mult in ((date(2027, 1, 2), 1.0), (date(2027, 1, 9), 1.1)):
            rows = [GradeSnapshot(taken=day, name="AAA", overall_score=90, overall_grade="A", price=10 * mult, mkt_cap=1e10),
                    GradeSnapshot(taken=day, name="FFF", overall_score=5, overall_grade="F", price=10 / mult, mkt_cap=1e10)]
            rows += [GradeSnapshot(taken=day, name=t, price=100 * (1.01 if day.day == 9 else 1)) for t in backtest.BENCHMARKS]
            GradeSnapshot.objects.bulk_create(rows)
        live = track_record.live_record()
        self.assertEqual(live["periods"], 1)
        self.assertAlmostEqual(live["total"]["A"], 0.1)
        self.assertAlmostEqual(live["total"]["SPY"], 0.01)

    def test_snapshot_once_a_day(self):
        StockInfo.objects.create(name="AAA", stock_price=12.0)
        StockSummary.objects.create(name="AAA", overall_grade="B", overall_score=70, mkt_cap=2e9)
        with mock.patch.object(track_record, "benchmark_prices", return_value={"SPY": 500.0}):
            self.assertEqual(track_record.take_snapshot(date(2027, 1, 2)), 2)
            self.assertEqual(track_record.take_snapshot(date(2027, 1, 2)), 0)


class PageTests(TestCase):
    def test_page_with_results(self):
        universe, ciks, fundamentals, prices = fake_market(stocks=150)
        months = backtest.month_ends(date(2013, 1, 1), date(2016, 11, 30))
        history = backtest.grade_history(universe, ciks, fundamentals, prices, months)
        SiteFact.put("track_record", {"backtest": backtest.summarise(history, {t: prices[t] for t in backtest.BENCHMARKS}),
                                      "live": {"since": "2027-01-02", "periods": 0}})
        page = self.client.get("/trackrecord").content.decode()
        self.assertIn("How the grades did since", page)
        self.assertIn("How the grades did since", page)
        self.assertIn("$10k became", page)
        self.assertIn("tr-line tr-a", page)
        self.assertIn("first results show after next Saturday", page.replace("The first", "first"))

    def test_page_before_any_results(self):
        page = self.client.get("/trackrecord").content.decode()
        self.assertIn("The back-test is running", page)


class TieTests(SimpleTestCase):
    def test_tied_scores_are_not_sorted_by_return(self):
        # Everyone has the same score: there should be no gap between the fifths.
        rows = [(f"T{n}", 50.0, "C", "C", "C", (n % 7 - 3) / 100) for n in range(100)]
        history = {date(2020, m, 28): rows for m in range(1, 13)}
        result = backtest.regression(history, lambda row: row[1])
        self.assertAlmostEqual(result["spread_annual"], (sum(r[5] for r in rows[80:]) - sum(r[5] for r in rows[:20])) / 20 * 12)
        self.assertLess(abs(result["spread_annual"]), 0.2)


class ExperimentTests(SimpleTestCase):
    def test_formulas_run_and_find_the_signal(self):
        from myapp.pipeline import grade_experiments
        universe, ciks, fundamentals, prices = fake_market(stocks=200, years=(2010, 2022))
        with mock.patch.object(grade_experiments, "load_data", return_value=(ciks, fundamentals, prices)):
            result = grade_experiments.run_experiments(universe, end=date(2022, 12, 31))
        current = result["formulas"]["current"]
        self.assertGreater(current["choose"]["regression"]["spread_annual"], 0)
        self.assertIn("top_fifth_by_size", current["check"])
        self.assertTrue(grade_experiments.summary_lines(result))
        # Momentum and the fake market's quality both exist in the data.
        self.assertIn("qvm", result["formulas"])
