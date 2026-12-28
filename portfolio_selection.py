"""Conservative research shortlist; never promotes an execution strategy."""
import math

MIN_SESSIONS = 90
MIN_EXECUTIONS = 30
MAX_DRAWDOWN = 5.0


def shortlist(report):
    rows = []
    for candidate in report["candidates"]:
        for universe, result in candidate["results"].items():
            checks = {
                "sample_size": result["sessions"] >= MIN_SESSIONS,
                "execution_count": result.get("execution_count", 0) >= MIN_EXECUTIONS,
                "ledger": result.get("ledger_reconciled") is True,
                "positive_return": math.isfinite(result["return_pct"]) and result["return_pct"] > 0,
                "drawdown": 0 <= result["max_drawdown_pct"] <= MAX_DRAWDOWN,
            }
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
            "eligible_count": len(rows), "leader": rows[0] if rows else None,
            "minimum_sessions": MIN_SESSIONS, "minimum_executions": MIN_EXECUTIONS,
            "maximum_drawdown_pct": MAX_DRAWDOWN,
            "independent_future_validation_required": True,
            "automatic_promotion": False, "real_money": False}
