"""Regression exercise of all candidate paths using isolated synthetic assets."""
import pandas as pd
import portfolio_candidate_research as research
import multi_etf_research as multi


def main():
    dates = pd.bdate_range("2026-08-03", periods=110).strftime("%Y-%m-%d")
    records = []
    for j, code in enumerate(research.ASSETS):
        for i, day in enumerate(dates):
            price = (600 + 10*j) * (1 + 0.002*i + 0.015*((i+j)%7))
            records.append({"Code": code, "Date": day, "O": price, "C": price*1.001})
    data = pd.DataFrame(records)
    executed = 0
    for candidate in research.candidates():
        results = multi.simulate(data, dates[-1], research.ASSETS, dates[65],
                                 True, use_gateway=True, **candidate)
        assert len(results) == 2
        for result in results.values():
            assert result["ledger_reconciled"]
            assert result["sessions"] == 45
            assert result["cash_yen"] >= 0
            executed += result["execution_count"]
    assert executed > 0
    print("54 portfolio execution paths PASS", executed)


if __name__ == "__main__":
    main()
