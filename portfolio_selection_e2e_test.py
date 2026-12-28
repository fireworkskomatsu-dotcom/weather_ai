"""Exercise selection, independent registration, rejection and rotation."""
from portfolio_selection import shortlist, independent_validation


def main():
    strong = {"sessions": 100, "execution_count": 40, "completed_positions": 12,
              "ledger_reconciled": True, "return_pct": 6, "max_drawdown_pct": 2,
              "buy_hold_1321_pct": 3, "fixed_30pct_equal_weight_pct": 1,
              "complete_20_session_blocks": 5, "positive_monthlike_blocks": 4}
    report = {"as_of": "2027-06-01", "candidates": [
        {"candidate": {"window": 10}, "results": {"multi_etf": strong}},
        {"candidate": {"window": 20}, "results": {"multi_etf": dict(strong,return_pct=5)}},
        {"candidate": {"window": 60}, "results": {"multi_etf": dict(strong,sessions=1)}},
    ]}
    report["selection"] = shortlist(report)
    assert report["selection"]["eligible_count"] == 2
    empty = dict(strong, sessions=0, execution_count=0, completed_positions=0)
    simulate = lambda *args, **kwargs: {"multi_etf": empty}
    first = independent_validation(report,None,None,simulate,(),"2027-06-02")
    assert first["locked"]["start_date"] == "2027-06-03"
    assert first["locked"]["candidate"]["window"] == 10
    loss = dict(empty,sessions=2,max_drawdown_pct=6)
    failed = independent_validation(report,first,None,lambda *a,**k:{"multi_etf":loss},(),"2027-06-05")
    assert failed["status"] == "RESEARCH_REJECTED"
    second = independent_validation(report,failed,None,simulate,(),"2027-06-06")
    assert second["locked"]["candidate"]["window"] == 20
    assert second["locked"]["start_date"] == "2027-06-07"
    assert len(second["rejected_candidates"]) == 1
    assert second["automatic_promotion"] is False
    print("portfolio selection lifecycle PASS")


if __name__ == "__main__":
    main()
