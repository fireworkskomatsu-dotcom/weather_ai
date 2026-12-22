"""Compare fixed paper-only policies from newly recorded monitoring signals."""
import csv
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import paper_control_plane_ai as paper
from split_1321 import comparable_price

START_DATE = "2026-12-23"
POLICIES = ("current", "two_long_sessions", "recovery_above_ma20")
ROW_TYPE = "PAPER_SHADOW_V1"


def run(prices_path=paper.PRICES, history_path=paper.HISTORY, start=START_DATE):
    history = paper.read_history(history_path)
    forwards = [row for row in history if len(row) >= 19 and row[0] == "FORWARD_V1"
                and row[13] == "FRESH" and row[15] == paper.SYMBOL and row[16] >= start]
    last_date = max((row[16] for row in forwards), default="")
    if any(len(row) >= 3 and row[:3] == [ROW_TYPE, start, last_date] for row in history):
        return None
    prices, _ = paper.price_rows(prices_path)
    closes = []
    above_average = {}
    for row in prices:
        close = comparable_price(row["date"], row["C"])
        closes.append(close)
        above_average[row["date"]] = len(closes) >= 20 and close > sum(closes[-20:]) / 20

    results = {}
    for policy in POLICIES if forwards else ():
        long_streak = 0

        def entry_filter(account, signal):
            nonlocal long_streak
            long_streak = long_streak + 1 if signal["direction"] == "LONG" else 0
            if policy == "two_long_sessions":
                return long_streak >= 2
            if policy == "recovery_above_ma20":
                return account["consecutive_losses"] == 0 or above_average[signal["date"]]
            return True

        with TemporaryDirectory() as folder:
            isolated = Path(folder) / "history.csv"
            with isolated.open("w", encoding="utf-8", newline="") as stream:
                csv.writer(stream).writerows(forwards)
            reports = paper.process(prices_path=prices_path, history_path=isolated,
                                    entry_filter=entry_filter)
        if not reports:
            return None
        latest = reports[-1]
        results[policy] = {
            "benchmark": latest["benchmark"],
            "closed_trades": latest["paper_account"]["closed_trades"],
            "maximum_loss_streak": max(r["paper_account"]["consecutive_losses"] for r in reports),
            "risk_status": latest["risk"]["status"],
        }
    report = {
        "start_date": start, "as_of": last_date or None, "real_money": False,
        "status": "ACCUMULATING" if results else "WAITING_FOR_NEW_DATA",
        "monitoring_days": len({row[16] for row in forwards}),
        "policies": list(POLICIES), "results": results,
    }
    with history_path.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow([
            ROW_TYPE, start, last_date, datetime.now().astimezone().isoformat(),
            paper.encode_payload(report),
        ])
    return report
