"""Checks what Yahoo returns for past earnings (estimate vs reported EPS).

Run by the status job when a commit message contains [probe]. Not used by the site.
"""

import yfinance as yf

for ticker in ("AAPL", "NVDA", "SKHY"):
    stock = yf.Ticker(ticker)
    print(f"===== {ticker}", flush=True)
    try:
        frame = stock.get_earnings_dates(limit=12)
        print("get_earnings_dates columns:", None if frame is None else list(frame.columns))
        print(frame if frame is not None else None)
    except Exception as error:  # noqa: BLE001
        print("get_earnings_dates failed:", repr(error))
    try:
        frame = stock.earnings_history
        print("earnings_history columns:", None if frame is None else list(frame.columns))
        print(frame)
    except Exception as error:  # noqa: BLE001
        print("earnings_history failed:", repr(error))
