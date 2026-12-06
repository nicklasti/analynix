"""Turning saved data into what the stock page shows (no Django imports)."""

import math

STATEMENT_TITLES = (
    ("income", "Income statement", "income"),
    ("balance", "Balance sheet", "balance"),
    ("cash", "Cash flow", "cash_flow"),
)
BALANCE_PERIODS = 2  # the latest balance sheet and the one a year before


def money(value):
    """391035000000 -> '$391.04B'; None -> '–'."""
    if value is None:
        return "–"
    sign = "-" if value < 0 else ""
    number = abs(value)
    for limit, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if number >= limit:
            return f"{sign}${number / limit:.2f}{suffix}"
    return f"{sign}${number:,.0f}"


def shares(value):
    if value is None:
        return "–"
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(value) >= limit:
            return f"{value / limit:.2f}{suffix}"
    return f"{value:,.0f}"


def _cell(value, kind):
    if kind == "eps":
        return "–" if value is None else (f"-${abs(value):.2f}" if value < 0 else f"${value:.2f}")
    if kind == "shares":
        return shares(value)
    return money(value)


def _ratio_row(label, numerators, denominators, signed=False):
    values = []
    for top, bottom in zip(numerators, denominators):
        if top is None or not bottom:
            values.append(None)
        else:
            values.append(100 * top / abs(bottom))
    if not any(v is not None for v in values):
        return None
    cells = ["–" if v is None else (f"{v:+.1f}%" if signed else f"{v:.1f}%") for v in values]
    return {"label": label, "cells": cells, "derived": True, "negative": [v is not None and v < 0 for v in values]}


def _growth_row(label, values):
    growth = [None]
    for before, after in zip(values, values[1:]):
        growth.append(None if before in (None, 0) or after is None else (after - before) / abs(before))
    if not any(g is not None for g in growth):
        return None
    cells = ["–" if g is None else f"{100 * g:+.1f}%" for g in growth]
    return {"label": label, "cells": cells, "derived": True, "negative": [g is not None and g < 0 for g in growth]}


def statement_tables(financials, commentary=None):
    """The three statements as display tables, with growth and margin rows and the AI's
    takeaways: [{"key", "title", "periods", "rows": [{"label", "cells", "derived", "negative"}], "notes"}]."""
    financials = financials if isinstance(financials, dict) else {}
    commentary = commentary if isinstance(commentary, dict) else {}
    tables = []
    for key, title, note_key in STATEMENT_TITLES:
        table = financials.get(key) or {}
        periods, rows = list(table.get("periods") or []), list(table.get("rows") or [])
        if not periods or not rows:
            continue
        first = len(periods) - BALANCE_PERIODS if key == "balance" else 0
        first = max(first, 0)
        by_label = {row["label"]: row["values"] for row in rows}
        shown = []
        for row in rows:
            values = row["values"][first:]
            shown.append(
                {
                    "label": row["label"],
                    "cells": [_cell(v, row["kind"]) for v in values],
                    "derived": False,
                    "negative": [v is not None and v < 0 for v in values],
                }
            )
        if key == "income" and "Revenue" in by_label:
            revenue = by_label["Revenue"]
            extra = [
                _growth_row("Revenue growth", revenue),
                _ratio_row("Gross margin", by_label.get("Gross profit", [None] * len(revenue)), revenue),
                _ratio_row("Operating margin", by_label.get("Operating income", [None] * len(revenue)), revenue),
                _ratio_row("Net margin", by_label.get("Net income", [None] * len(revenue)), revenue),
            ]
            shown += [row for row in extra if row]
        tables.append(
            {
                "key": key,
                "title": title,
                "periods": periods[first:],
                "rows": shown,
                "notes": [str(n) for n in commentary.get(note_key) or []],
            }
        )
    return tables


def squeeze_verdict(short_float_fraction, days_to_cover):
    """(level, explanation) for the short-squeeze box, or None without data."""
    if short_float_fraction is None and days_to_cover is None:
        return None
    short = short_float_fraction or 0
    days = days_to_cover or 0
    if short >= 0.20 and days >= 5:
        return (
            "High",
            "A big share of the tradable shares is sold short, and short sellers would need a week or more "
            "of normal trading to buy them back. A jump in price could force them to buy fast.",
        )
    if short >= 0.10 or days >= 7:
        return (
            "Moderate",
            "Short selling is above average. A squeeze is possible if good news pushes the price up, but it "
            "isn't extreme.",
        )
    return ("Low", "Few shares are sold short compared with how much trades each day, so a squeeze is unlikely.")


def price_return(points, days=365):
    """The % change over the last `days` of a [[date, close], ...] series, or None."""
    if len(points) < 2:
        return None
    from datetime import date, timedelta

    last_day = date.fromisoformat(points[-1][0])
    start = (last_day - timedelta(days=days)).isoformat()
    earlier = [p for p in points if p[0] <= start]
    if not earlier:
        return None
    before = earlier[-1][1]
    after = points[-1][1]
    if not before or math.isnan(before) or math.isnan(after):
        return None
    return 100 * (after - before) / before
