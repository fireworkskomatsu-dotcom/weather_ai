"""Compare fixed paper-only policies from newly recorded monitoring signals."""
import csv
import hashlib
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import paper_control_plane_ai as paper
from split_1321 import comparable_price

START_DATE = "2026-12-23"
POLICIES = ("current", "two_long_sessions", "recovery_above_ma20")
ROW_TYPE = "PAPER_SHADOW_V1"
SCHEMA_VERSION = 13
FIXED_EXPOSURE = 0.15
REFERENCE_ALLOCATIONS = (0.0, 0.05, 0.10, FIXED_EXPOSURE, 0.25, 1.0)


def maximum_drawdown(values):
    peak = values[0]
    worst = 0.0
    for value in values:
        peak = max(peak, value)
        worst = max(worst, (1 - value / peak) * 100)
    return round(worst, 4)


def allocation_path(prices, allocation):
    return [1 - allocation + allocation * price / prices[0] for price in prices]


def fixed_allocation(prices, allocation=FIXED_EXPOSURE):
    """Allocate once at inception, then hold shares and cash."""
    wealth = allocation_path(prices, allocation)
    return {
        "initial_allocation_pct": allocation * 100,
        "return_pct": round((wealth[-1] - 1) * 100, 4) if len(prices) > 1 else None,
        "max_drawdown_pct": maximum_drawdown(wealth),
    }


def compare_allocations(prices, equity):
    strategy_return = (equity[-1] / paper.INITIAL_CASH - 1) * 100
    daily_returns = [after / before - 1 for before, after in zip(equity, equity[1:])]
    comparisons = []
    for allocation in REFERENCE_ALLOCATIONS:
        reference = fixed_allocation(prices, allocation)
        path = allocation_path(prices, allocation)
        daily_excess = [
            actual - (after / before - 1)
            for actual, before, after in zip(daily_returns, path, path[1:])
        ]
        benchmark_return = reference["return_pct"]
        comparisons.append({
            **reference,
            "excess_return_pp": (
                round(strategy_return - benchmark_return, 4)
                if benchmark_return is not None else None
            ),
            "comparable_intervals": len(daily_excess),
            "outperformed_intervals": sum(value > 1e-10 for value in daily_excess),
            "underperformed_intervals": sum(value < -1e-10 for value in daily_excess),
        })
    return comparisons


def monitoring_coverage(prices, forwards, start, end):
    """Measure coverage on available 1321 bars, not a presumed holiday calendar."""
    sessions = {row["date"] for row in prices if start <= row["date"] <= end}
    valid = {row[16] for row in forwards if row[18] in {"LONG", "SHORT", "SKIP"}}
    missing = sorted(sessions - valid)
    return {
        "price_sessions": len(sessions),
        "sessions_with_valid_signal": len(sessions & valid),
        "missing_signal_dates": missing,
        "signal_dates_without_price": sorted(valid - sessions),
        "coverage_pct": round(100 * len(sessions & valid) / len(sessions), 2) if sessions else None,
    }


def missing_target_bars(prices_path, target_dates, start, end):
    """Use the domestic TOPIX ETF as a cross-check for missing 1321 bars."""
    if not end:
        return []
    with prices_path.open(encoding="utf-8", newline="") as stream:
        reference_dates = {
            row["Date"] for row in csv.DictReader(stream)
            if row["Code"] in {"1306", "13060"} and start <= row["Date"] <= end
        }
    return sorted(reference_dates - target_dates)


def run(prices_path=paper.PRICES, history_path=paper.HISTORY, start=START_DATE):
    history = paper.read_history(history_path)
    forwards = [row for row in history if len(row) >= 19 and row[0] == "FORWARD_V1"
                and row[13] == "FRESH" and row[15] == paper.SYMBOL and row[16] >= start]
    last_date = max((row[16] for row in forwards), default="")
    prices, anomalies = paper.price_rows(prices_path)
    coverage = monitoring_coverage(prices, forwards, start, last_date)
    coverage["late_signal_dates"] = sorted({
        row[16] for row in forwards
        if row[2][:10] > row[16]
    })
    coverage["missing_target_bar_dates"] = missing_target_bars(
        prices_path, {row["date"] for row in prices}, start, last_date
    ) if prices_path.exists() else []
    coverage["price_anomalies"] = anomalies
    blocked = bool(coverage["missing_target_bar_dates"] or coverage["signal_dates_without_price"]
                   or (forwards and anomalies))
    # Reevaluate corrections to existing bars and signals, even when the
    # latest session date and coverage counts have not changed.
    fingerprint = hashlib.sha256(paper.encode_payload({
        "prices": [row for row in prices if row["date"] <= last_date],
        "signals": forwards,
    }).encode("ascii")).hexdigest()
    status = "INPUT_BLOCKED" if blocked else "ACCUMULATING" if forwards else "WAITING_FOR_NEW_DATA"
    previous = next((
        paper.decode_payload(row[4]) or {}
        for row in reversed(history)
        if len(row) >= 5 and row[:3] == [ROW_TYPE, start, last_date]
    ), {})
    if (previous.get("status") != "REPLAY_INCOMPLETE"
            and previous.get("schema_version") == SCHEMA_VERSION
            and previous.get("status") == status
            and previous.get("input_sha256") == fingerprint
            and previous.get("monitoring_coverage") == coverage):
        return None
    forwards = [row for row in forwards if row[18] in {"LONG", "SHORT", "SKIP"}]
    closes = []
    above_average = {}
    close_by_date = {}
    for row in prices:
        close = comparable_price(row["date"], row["C"])
        closes.append(close)
        close_by_date[row["date"]] = close
        above_average[row["date"]] = len(closes) >= 20 and close > sum(closes[-20:]) / 20

    results = {}
    for policy in POLICIES if forwards and not blocked else ():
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
        if not reports or reports[-1]["target_date"] != last_date:
            results = {}
            status = "REPLAY_INCOMPLETE"
            break
        latest = reports[-1]
        equity = [r["paper_account"]["equity"] for r in reports]
        buy_hold = [close_by_date[r["target_date"]] for r in reports]
        allocation = fixed_allocation(buy_hold)
        strategy_return = latest["benchmark"].get("paper_strategy_pct")
        invested = sum(r["paper_account"]["position"] > 0 for r in reports)
        results[policy] = {
            "evaluation_start_date": reports[0]["target_date"],
            "evaluation_end_date": latest["target_date"],
            "evidence_status": "TRADES_OBSERVED" if latest["paper_account"]["closed_trades"] else "NO_CLOSED_TRADES",
            "benchmark": latest["benchmark"],
            "closed_trades": latest["paper_account"]["closed_trades"],
            "maximum_loss_streak": max(r["paper_account"]["consecutive_losses"] for r in reports),
            "risk_status": latest["risk"]["status"],
            "paper_max_drawdown_pct": maximum_drawdown([paper.INITIAL_CASH, *equity]),
            "buy_hold_max_drawdown_pct": maximum_drawdown(buy_hold),
            "sessions": len(reports),
            "invested_sessions": invested,
            "invested_session_pct": round(100 * invested / len(reports), 2),
            "fixed_allocation_benchmark": allocation,
            "allocation_comparisons": compare_allocations(buy_hold, equity),
            "excess_vs_fixed_allocation_pct": (
                round(strategy_return - allocation["return_pct"], 4)
                if strategy_return is not None and allocation["return_pct"] is not None else None
            ),
        }
    if results:
        baseline = results["current"]["benchmark"].get("paper_strategy_pct")
        for result in results.values():
            performance = result["benchmark"].get("paper_strategy_pct")
            result["excess_vs_current_pct"] = (
                round(performance - baseline, 4)
                if performance is not None and baseline is not None else None
            )
    report = {
        "schema_version": SCHEMA_VERSION,
        "input_sha256": fingerprint,
        "start_date": start, "as_of": last_date or None, "real_money": False,
        "status": status if results or blocked or status == "REPLAY_INCOMPLETE" else "WAITING_FOR_NEW_DATA",
        "monitoring_days": len({row[16] for row in forwards}),
        "policies": list(POLICIES), "results": results,
        "monitoring_coverage": coverage,
    }
    with history_path.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow([
            ROW_TYPE, start, last_date, datetime.now().astimezone().isoformat(),
            paper.encode_payload(report),
        ])
    return report
