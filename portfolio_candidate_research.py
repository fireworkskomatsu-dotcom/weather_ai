"""Pre-registered portfolio grid, evaluated independently as paper research."""
import csv
from datetime import datetime
from zoneinfo import ZoneInfo
import hashlib
import json
import pandas as pd
from pathlib import Path
import multi_etf_research as multi
import paper_control_plane_ai as paper
from portfolio_selection import shortlist, independent_validation

START = "2027-01-05"
KIND = "PORTFOLIO_GRID_V1"
ASSETS = (*multi.ASSETS, "25580", "15400")


def candidates():
    return [{"window": window, "max_weight": weight, "top_n": count}
            for window in (10, 20, 60) for weight in (0.05, 0.10, 0.15)
            for count in (1, 2, 3)]


def run(data, end, history_path=paper.HISTORY):
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    grid = candidates()
    registry = {"start": START, "assets": list(ASSETS), "grid": grid,
                "total_allocation_cap": 0.30, "one_way_cost": multi.COST,
                "model": "previous_close_momentum_next_open_integer_lots"}
    digest = hashlib.sha256(json.dumps(registry, sort_keys=True).encode()).hexdigest()
    history_path = Path(history_path)
    old = [paper.decode_payload(r[3]) for r in paper.read_history(history_path)
           if len(r) >= 4 and r[0] == KIND]
    if old and any(not r or r.get("registry_sha256") != digest for r in old):
        raise RuntimeError("Portfolio registry changed")
    if old and end < old[-1]["as_of"]:
        raise RuntimeError("Portfolio evaluation date regressed")
    if not old and now.date().isoformat() >= START:
        raise RuntimeError("Portfolio registration deadline passed")
    results = []
    for candidate in grid:
        result = multi.simulate(data, end, ASSETS, START, True, use_gateway=True, **candidate)
        results.append({"candidate": candidate, "results": result})
    from portfolio_selection import MIN_SESSIONS, MIN_EXECUTIONS, MIN_COMPLETED_POSITIONS, MAX_DRAWDOWN
    report = {"registry_sha256": digest, "registry": registry,
              "evaluation_rules": {"minimum_sessions": MIN_SESSIONS,
                                   "minimum_executions": MIN_EXECUTIONS,
                                   "minimum_completed_positions": MIN_COMPLETED_POSITIONS,
                                   "maximum_drawdown_pct": MAX_DRAWDOWN,
                                   "minimum_positive_block_fraction": 0.75,
                                   "references": ["cash", "1321_buy_hold", "fixed_30pct_equal_weight"]},
              "as_of": end, "real_money": False, "official_eligible": False,
              "status": "ACCUMULATING", "candidates": results}
    report["selection"] = shortlist(report)
    all_results = [value for candidate in results for value in candidate["results"].values()]
    report["execution_audit"] = {
        "strategy_count": len(all_results),
        "reconciled_count": sum(value.get("ledger_reconciled") is True for value in all_results),
        "total_simulated_executions": sum(value.get("execution_count", 0) for value in all_results),
    }
    previous = old[-1].get("independent_validation") if old else None
    report["independent_validation"] = independent_validation(
        report, previous, data, multi.simulate, ASSETS, now.date().isoformat()
    )
    adaptive_kind = "PORTFOLIO_ADAPTIVE_V1"
    adaptive_start = "2027-01-06"
    adaptive_old = [paper.decode_payload(r[3]) for r in paper.read_history(history_path)
                    if len(r) >= 4 and r[0] == adaptive_kind]
    if adaptive_old or now.date().isoformat() < adaptive_start:
        adaptive_report = {"start": adaptive_start, "as_of": end,
                           "rule": "1321_60day_trend_and_annualized_volatility_30pct",
                           "defensive_weight": 0.05, "normal_weight": 0.15,
                           "max_total_weight": 0.30, "real_money": False,
                           "results": multi.simulate(data, end, ASSETS, adaptive_start,
                                                     True, use_gateway=True, adaptive=True)}
        if not adaptive_old or adaptive_old[-1] != adaptive_report:
            with history_path.open("a", encoding="utf-8", newline="") as stream:
                csv.writer(stream, lineterminator="\n").writerow(
                    [adaptive_kind, end, now.isoformat(), paper.encode_payload(adaptive_report)])
    if old and old[-1] == report:
        return report
    with history_path.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow(
            [KIND, end, now.isoformat(), paper.encode_payload(report)])
    return report
