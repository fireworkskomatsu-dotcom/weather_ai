"""Conservative research shortlist; never promotes an execution strategy."""
import math
from datetime import timedelta
import pandas as pd

MIN_SESSIONS = 90
MIN_EXECUTIONS = 30
MIN_COMPLETED_POSITIONS = 10
MAX_DRAWDOWN = 5.0


def beats_reference(result):
    references = [result.get("buy_hold_1321_pct"), result.get("fixed_30pct_equal_weight_pct")]
    return (all(isinstance(value, (int, float)) and math.isfinite(value) for value in references)
            and result["return_pct"] > max(0, *references))


def stable_blocks(result):
    completed = result.get("complete_20_session_blocks", 0)
    positive = result.get("positive_monthlike_blocks", 0)
    return completed >= 4 and 0 <= positive <= completed and positive * 4 >= completed * 3


def shortlist(report):
    rows = []
    evaluated = 0
    failed_checks = {}
    for candidate in report["candidates"]:
        for universe, result in candidate["results"].items():
            checks = {
                "sample_size": result["sessions"] >= MIN_SESSIONS,
                "execution_count": result.get("execution_count", 0) >= MIN_EXECUTIONS,
                "completed_positions": result.get("completed_positions", 0) >= MIN_COMPLETED_POSITIONS,
                "ledger": result.get("ledger_reconciled") is True,
                "positive_return": math.isfinite(result["return_pct"]) and result["return_pct"] > 0,
                "beats_reference": beats_reference(result),
                "stable_blocks": stable_blocks(result),
                "drawdown": 0 <= result["max_drawdown_pct"] <= MAX_DRAWDOWN,
            }
            evaluated += 1
            for name, passed in checks.items():
                if not passed:
                    failed_checks[name] = failed_checks.get(name, 0) + 1
            if all(checks.values()):
                rows.append({
                    "candidate": candidate["candidate"], "universe": universe,
                    "return_pct": result["return_pct"],
                    "max_drawdown_pct": result["max_drawdown_pct"],
                    "score": result["return_pct"] - result["max_drawdown_pct"],
                })
    rows.sort(key=lambda row: (-row["score"], row["max_drawdown_pct"],
                               row["universe"], str(row["candidate"])))
    return {"status": "RESEARCH_SHORTLIST" if rows else "INSUFFICIENT_EVIDENCE",
            "evaluated_count": evaluated, "failed_check_counts": failed_checks,
            "eligible_count": len(rows), "leader": rows[0] if rows else None,
            "eligible_ranking": rows,
            "minimum_sessions": MIN_SESSIONS, "minimum_executions": MIN_EXECUTIONS,
            "minimum_completed_positions": MIN_COMPLETED_POSITIONS,
            "maximum_drawdown_pct": MAX_DRAWDOWN,
            "minimum_positive_block_fraction": 0.75,
            "independent_future_validation_required": True,
            "automatic_promotion": False, "real_money": False}


def independent_validation(report, previous, data, simulator, assets, today):
    """Lock the first eligible candidate and evaluate only later sessions."""
    if previous and previous.get("status") == "RESEARCH_PASS":
        return previous
    rejected = list((previous or {}).get("rejected_candidates", []))
    if previous and previous.get("status") == "RESEARCH_REJECTED":
        rejected.append({**previous["locked"],
                         "rejected_as_of": previous.get("evaluated_as_of"),
                         "rejection_reason": previous.get("rejection_reason")})
        previous = None
    if previous and previous.get("locked"):
        locked = previous["locked"]
    else:
        ranking = report["selection"].get("eligible_ranking") or []
        leader = next((row for row in ranking if not any(
            old["candidate"] == row["candidate"] and old["universe"] == row["universe"]
            for old in rejected)), None)
        if leader is None:
            return {"status": "WAITING_FOR_ELIGIBLE_CANDIDATE", "locked": None,
                    "rejected_candidates": rejected,
                    "real_money": False}
        # The actual registration date, not the historical scoring date,
        # determines when an independent evaluation can begin.
        locked = {"candidate": leader["candidate"], "universe": leader["universe"],
                  "selection_as_of": report["as_of"], "registered_at": today,
                  "start_date": (pd.Timestamp(today) + timedelta(days=1)).date().isoformat()}
    result = simulator(data, report["as_of"], assets, locked["start_date"], True,
                       use_gateway=True, **locked["candidate"])[locked["universe"]]
    mature = (result["sessions"] >= MIN_SESSIONS
              and result.get("execution_count", 0) >= MIN_EXECUTIONS
              and result.get("completed_positions", 0) >= MIN_COMPLETED_POSITIONS)
    passed = (mature and result.get("ledger_reconciled") is True
              and beats_reference(result) and stable_blocks(result)
              and result["max_drawdown_pct"] <= MAX_DRAWDOWN)
    early_rejection = (result["max_drawdown_pct"] > MAX_DRAWDOWN
                       or result.get("ledger_reconciled") is not True)
    rejection_reason = ("DRAWDOWN_LIMIT" if result["max_drawdown_pct"] > MAX_DRAWDOWN
                        else "LEDGER_MISMATCH" if result.get("ledger_reconciled") is not True
                        else "PERFORMANCE_GATE" if mature and not passed else None)
    return {"locked": locked, "result": result, "evaluated_as_of": report["as_of"],
            "rejected_candidates": rejected,
            "status": "RESEARCH_PASS" if passed else "RESEARCH_REJECTED" if mature or early_rejection else "ACCUMULATING",
            "early_rejection": early_rejection,
            "rejection_reason": rejection_reason,
            "automatic_promotion": False, "real_money": False}
