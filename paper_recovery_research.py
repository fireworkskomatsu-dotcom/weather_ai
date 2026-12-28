"""Isolated prospective comparison of loss-streak recovery policies."""
import csv
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime
from zoneinfo import ZoneInfo
import paper_control_plane_ai as paper
from split_1321 import comparable_price

START = "2027-01-05"
KIND = "PAPER_RECOVERY_V1"
POLICIES = (("permanent_stop", 0), ("recovery_5", 5), ("recovery_10", 10))


def run(prices_path=paper.PRICES, history_path=paper.HISTORY, start=START,
        experimental=False):
    kind = "PAPER_RECOVERY_V2" if experimental else KIND
    policies = (("permanent_stop", 0), ("recovery_3_confirm", 3),
                ("recovery_7_confirm", 7), ("recovery_15_confirm", 15)) if experimental else POLICIES
    history = paper.read_history(history_path)
    old = [r for r in history if len(r) >= 4 and r[0] == kind and r[1] == start]
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    if not old and start == START and now.date().isoformat() >= START:
        raise RuntimeError("Recovery registration deadline missed")
    forwards = [r for r in history if len(r) >= 19 and r[0] == "FORWARD_V1"
                and r[13] == "FRESH" and r[16] >= start]
    prices, anomalies = paper.price_rows(prices_path)
    market = {}
    closes = []
    for i, row in enumerate(prices):
        closes.append(comparable_price(row["date"], row["C"]))
        market[row["date"]] = (i, len(closes) >= 20 and closes[-1] > sum(closes[-20:])/20)
    results = {}
    for name, wait in policies:
        last_loss = None
        loss_count = 0
        trial_used = False
        long_streak = 0

        def recovery(account, signal, checks):
            nonlocal last_loss, loss_count, trial_used, long_streak
            index, trend = market[signal["date"]]
            long_streak = long_streak + 1 if signal["direction"] == "LONG" else 0
            if account["losses"] > loss_count:
                last_loss = index
                loss_count = account["losses"]
                trial_used = False
            # Permit a risk-reducing exit from a trial position.
            if wait and checks["side"] == "SELL":
                return account["position"] > 0
            allowed = (wait and not trial_used and last_loss is not None
                       and index - last_loss >= wait and trend
                       and (not experimental or long_streak >= 2)
                       and account["consecutive_losses"] >= 3
                       and checks["side"] == "BUY"
                       and all(v for k,v in checks["checks"].items() if k != "loss_streak_limit_ok"))
            if allowed:
                trial_used = True
            return bool(allowed)

        if not forwards or anomalies:
            continue
        with TemporaryDirectory() as folder:
            path = Path(folder)/"history.csv"
            with path.open("w", newline="", encoding="utf-8") as stream:
                csv.writer(stream).writerows(forwards)
            records = paper.process(prices_path, path, recovery_filter=recovery if wait else None)
        if not records:
            continue
        last = records[-1]
        account = last["paper_account"]
        count = account["closed_trades"]
        previous = paper.INITIAL_CASH
        peak = previous
        drawdown = 0.0
        positive = negative = 0
        for record in records:
            equity = record["paper_account"]["equity"]
            positive += equity > previous + 0.005
            negative += equity < previous - 0.005
            peak = max(peak, equity)
            drawdown = max(drawdown, 100 * (1 - equity / peak))
            previous = equity
        results[name] = {"benchmark": last["benchmark"], "closed_trades": count,
                         "evaluation_start_date": records[0]["target_date"],
                         "evaluation_end_date": last["target_date"],
                         "daily_win_rate_pct": round(100*positive/(positive+negative),2) if positive+negative else None,
                         "max_drawdown_pct": round(drawdown,4),
                         "win_rate_pct": 100*account["wins"]/count if count else None,
                         "maximum_loss_streak": max(r["paper_account"]["consecutive_losses"] for r in records)}
    report = {"start": start, "policies": [list(p) for p in policies],
              "required_consecutive_long_signals": 2 if experimental else 1,
              "as_of": max((r[16] for r in forwards), default=None),
              "results": results, "real_money": False, "official_eligible": False}
    if old and paper.decode_payload(old[-1][3]) == report:
        return report
    with Path(history_path).open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow([kind,start,now.isoformat(),paper.encode_payload(report)])
    return report
