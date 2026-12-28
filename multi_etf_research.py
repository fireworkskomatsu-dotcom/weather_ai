"""Prospective long-only ETF allocation comparison, research simulation."""
import csv
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import pandas as pd
import numpy as np
import paper_control_plane_ai as paper
from split_1321 import comparable_price
from paper_order_gateway import PaperGateway
import math

START = "2026-12-29"
ASSETS = ("13210", "13060", "14750")
KIND = "MULTI_ETF_RESEARCH_V1"
WINDOW = 20
MAX_WEIGHT = 0.15
COST = 0.001


def check_synchronized(data, end, assets):
    latest = data[data.Date <= end].groupby("Code")["Date"].max()
    missing = [code for code in assets if latest.get(code) != end]
    if missing:
        raise RuntimeError("Expanded ETF prices not synchronized: " + ",".join(missing))


def record_expanded_health(history_path, status, reason=None):
    history_path = Path(history_path)
    report = {"status": status, "reason": reason, "real_money": False}
    previous = next((paper.decode_payload(r[3]) for r in reversed(paper.read_history(history_path))
                     if len(r) >= 4 and r[0] == "MULTI_ETF_HEALTH_V1"), None)
    if previous == report:
        return
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    with history_path.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow(
            ["MULTI_ETF_HEALTH_V1", now.date().isoformat(), now.isoformat(), paper.encode_payload(report)])


def simulate(data, end, assets=ASSETS, start=START, integer_lots=False,
             window=WINDOW, max_weight=MAX_WEIGHT, top_n=1, use_gateway=False,
             adaptive=False):
    if (type(window) is not int or window < 2 or type(top_n) is not int
            or top_n < 1 or not math.isfinite(max_weight) or not 0 < max_weight <= 0.30
            or not assets or len(set(assets)) != len(assets)
            or (use_gateway and not integer_lots)):
        raise ValueError("Invalid portfolio simulation configuration")
    if assets[0] != "13210":
        raise ValueError("Comparison requires 1321 as the first reference asset")
    data = data.copy()
    data["Code"] = data["Code"].astype(str)
    data["Date"] = pd.to_datetime(data["Date"], format="%Y-%m-%d", errors="raise").dt.strftime("%Y-%m-%d")
    if data.loc[data.Code.isin(assets), "Date"].isna().any():
        raise ValueError("Missing portfolio session date")
    data = data[data.Code.isin(assets) & (data.Date <= end)]
    if data.duplicated(["Date", "Code"]).any():
        raise ValueError("Duplicate ETF prices")
    for col in ("O", "C"):
        data[col] = [comparable_price(d, v) if c == "13210" else v
                     for d, c, v in data[["Date", "Code", col]].itertuples(index=False, name=None)]
    close = data.pivot(index="Date", columns="Code", values="C").sort_index()
    opened = data.pivot(index="Date", columns="Code", values="O").sort_index()
    if set(close.columns) != set(assets):
        raise ValueError("Incomplete ETF sessions")
    # Use only the common historical warm-up, but reject missing sessions
    # once the prospective comparison starts.
    if close.loc[start:].isna().any().any() or opened.loc[start:].isna().any().any():
        raise ValueError("Incomplete prospective ETF sessions")
    common = close.dropna().index.intersection(opened.dropna().index)
    close, opened = close.loc[common], opened.loc[common]
    required_warmup = max(window, 60) if adaptive else window
    if len(close.loc[close.index < start]) < required_warmup and len(close.loc[start:]):
        raise ValueError("Insufficient pre-registration warmup history")
    if not (np.isfinite(close.to_numpy(dtype=float)).all()
            and np.isfinite(opened.to_numpy(dtype=float)).all()
            and (close > 0).all().all() and (opened > 0).all().all()):
        raise ValueError("Invalid ETF price")
    results = {}
    for name, universe in (("1321_only", assets[:1]), ("multi_etf", assets)):
        cash = paper.INITIAL_CASH
        holdings = {c: 0.0 for c in assets}
        previous = cash
        peak = cash
        drawdown = 0.0
        wins = losses = days = 0
        gateway = PaperGateway(cash=int(paper.INITIAL_CASH)*100) if use_gateway else None
        execution_count = 0
        completed_positions = 0
        profitable_positions = 0
        loss_streak = maximum_loss_streak = 0
        position_cashflows = {c: 0.0 for c in assets}
        turnover_yen = 0.0
        modeled_cost_yen = 0.0
        invested_sessions = 0
        exposure_sum = 0.0
        maximum_exposure_pct = 0.0
        regime_sessions = {"normal": 0, "defensive": 0}
        first_open = None
        first_prices = None
        daily_returns = []
        for i in range(max(window,60) if adaptive else window, len(close)):
            if close.index[i] < start:
                continue
            if first_open is None:
                first_open = float(opened.iloc[i][assets[0]])
                first_prices = opened.iloc[i]
            active_window, active_cap, active_count = window, max_weight, top_n
            if adaptive:
                target = close[assets[0]].iloc[i-60:i]
                volatility = target.pct_change().dropna().std() * math.sqrt(252)
                if volatility > 0.30 or target.iloc[-1] < target.mean():
                    active_window, active_cap, active_count = 60, 0.05, 2
                    regime_sessions["defensive"] += 1
                else:
                    active_window, active_cap, active_count = 20, 0.15, 2
                    regime_sessions["normal"] += 1
            momentum = close.iloc[i-1] / close.iloc[i-active_window] - 1
            eligible = sorted((c for c in universe if momentum[c] > 0),
                              key=lambda c: (-momentum[c], c))
            chosen = eligible[:active_count]
            equity = cash + sum(holdings[c] * opened.iloc[i][c] for c in assets)
            weight = min(active_cap, 0.30 / max(1, len(chosen)))
            desired = {c: equity * weight / opened.iloc[i][c] if c in chosen else 0.0 for c in assets}
            if integer_lots:
                lots = {"13210": 10, "13060": 10, "14750": 10, "25580": 1, "15400": 1}
                desired = {c: int(q / lots[c]) * lots[c] for c, q in desired.items()}
            projected = sum(desired[c] * opened.iloc[i][c] for c in assets)
            if projected > equity * 0.30 + 0.000001 or any(
                desired[c] * opened.iloc[i][c] > equity * active_cap + 0.000001 for c in assets
            ):
                raise RuntimeError("Portfolio target exceeds allocation limits")
            for c in sorted(assets, key=lambda c: desired[c] - holdings[c]):
                delta = desired[c] - holdings[c]
                if holdings[c] > 0 and desired[c] == 0:
                    completed_positions += 1
                cash_before = cash
                turnover_yen += abs(delta) * opened.iloc[i][c]
                if gateway is not None and delta:
                    side = "BUY" if delta > 0 else "SELL"
                    # Integer monetary units are sen here, with modeled cost
                    # included in the simulated settlement price.
                    raw = float(opened.iloc[i][c]) * 100
                    quote = math.ceil(raw*(1+COST)) if delta > 0 else math.floor(raw*(1-COST))
                    modeled_cost_yen += abs(delta) * abs(quote - raw) / 100
                    order_id = f"{close.index[i]}:{c}"
                    gateway.submit(order_id, c[:4], side, int(abs(delta)), quote)
                    gateway.fill(order_id, order_id, int(abs(delta)), quote)
                    execution_count += 1
                    cash = gateway.cash / 100
                elif gateway is None:
                    modeled_cost_yen += abs(delta) * opened.iloc[i][c] * COST
                    cash -= delta * opened.iloc[i][c] + abs(delta) * opened.iloc[i][c] * COST
                position_cashflows[c] += cash - cash_before
                if holdings[c] > 0 and desired[c] == 0:
                    profitable_positions += position_cashflows[c] > 0.005
                    loss_streak = loss_streak + 1 if position_cashflows[c] < -0.005 else 0
                    maximum_loss_streak = max(maximum_loss_streak, loss_streak)
                    position_cashflows[c] = 0.0
                holdings[c] = desired[c]
            if gateway is not None and (
                gateway.cash != round(cash * 100)
                or any(gateway.holdings.get(c[:4], 0) != holdings[c] for c in assets)
            ):
                raise RuntimeError("Portfolio and execution account diverged")
            value = cash + sum(holdings[c] * close.iloc[i][c] for c in assets)
            invested_sessions += any(q > 0 for q in holdings.values())
            exposure_sum += 100 * (value - cash) / value if value > 0 else 0
            maximum_exposure_pct = max(maximum_exposure_pct, 100*(value-cash)/value if value > 0 else 0)
            wins += value > previous + 0.005
            losses += value < previous - 0.005
            daily_returns.append(value / previous - 1)
            days += 1
            peak = max(peak, value)
            drawdown = max(drawdown, 100 * (1 - value / peak))
            previous = value
        results[name] = {"sessions": days, "return_pct": round((previous / paper.INITIAL_CASH - 1)*100, 4),
                         "positive_days": wins, "negative_days": losses,
                         "daily_win_rate_pct": round(100*wins/(wins+losses), 2) if wins+losses else None,
                         "max_drawdown_pct": round(drawdown, 4)}
        results[name].update({
            "turnover_yen": round(turnover_yen, 2),
            "completed_positions": completed_positions,
            "profitable_completed_positions": profitable_positions,
            "maximum_position_loss_streak": maximum_loss_streak,
            "position_win_rate_pct": round(100*profitable_positions/completed_positions,2) if completed_positions else None,
            "modeled_execution_cost_yen": round(modeled_cost_yen, 2),
            "positive_monthlike_blocks": sum(
                math.prod(1+r for r in daily_returns[i:i+20]) > 1
                for i in range(0, len(daily_returns)-19, 20)
            ),
            "complete_20_session_blocks": len(daily_returns)//20,
            "invested_sessions": invested_sessions,
            "invested_session_pct": round(100*invested_sessions/days, 2) if days else None,
            "average_exposure_pct": round(exposure_sum/days, 2) if days else None,
            "maximum_marked_exposure_pct": round(maximum_exposure_pct, 2) if days else None,
            "cash_return_pct": 0.0,
            "buy_hold_1321_pct": round(100*(float(close.iloc[-1][assets[0]])/first_open-1),4) if first_open else None,
            "fixed_30pct_equal_weight_pct": (
                round(30 * float((close.iloc[-1] / first_prices - 1).mean()),4)
                if first_prices is not None else None
            ),
        })
        if gateway is not None:
            if not gateway.reconcile():
                raise RuntimeError("Offline portfolio ledger mismatch")
            results[name].update({"execution_count": execution_count,
                                  "ledger_reconciled": True,
                                  "cash_yen": round(cash, 2),
                                  "holdings": {c: int(q) for c,q in holdings.items()},
                                  "execution_mode": "OFFLINE_PAPER_GATEWAY"})
        if adaptive:
            results[name]["regime_sessions"] = regime_sessions
    return results


def run(prices_path=paper.PRICES, history_path=paper.HISTORY):
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    data = pd.read_csv(prices_path, dtype={"Code": str})
    dates = data.loc[data.Code == ASSETS[0], "Date"]
    today = now.date().isoformat()
    eligible = dates[dates <= today] if now.hour >= 16 else dates[dates < today]
    if eligible.empty:
        return None
    end = str(eligible.max())
    history_path = Path(history_path)
    old = [r for r in paper.read_history(history_path) if r and r[0] == KIND]
    if old and end < old[-1][1]:
        raise RuntimeError("ETF comparison date regressed")
    if not old and today >= START:
        raise RuntimeError("Prospective registration deadline missed")
    report = {"start_date": START, "as_of": end, "assets": list(ASSETS),
              "window": WINDOW, "maximum_allocation": MAX_WEIGHT, "one_way_cost": COST,
              "model": "FRACTIONAL_NOTIONAL_DAILY_REBALANCE",
              "real_money": False, "official_eligible": False,
              "results": simulate(data, end)}
    if old and paper.decode_payload(old[-1][3]) == report:
        return report
    with history_path.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow([KIND, end, now.isoformat(), paper.encode_payload(report)])
    return report


def run_expanded(prices_path=paper.PRICES, history_path=paper.HISTORY):
    from fetch_prices_v2 import rows_for_symbol, COLUMNS, build_with_retry
    import yfinance as yf
    start = "2027-01-04"
    kind = "MULTI_ETF_RESEARCH_V2"
    assets = (*ASSETS, "25580", "15400")
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    history_path = Path(history_path)
    old = [r for r in paper.read_history(history_path) if r and r[0] == kind]
    if not old and now.date().isoformat() >= start:
        raise RuntimeError("Expanded research registration deadline missed")
    data = pd.read_csv(prices_path, dtype={"Code": str})
    today = now.date().isoformat()
    dates = data.loc[data.Code == ASSETS[0], "Date"]
    end = str((dates[dates <= today] if now.hour >= 16 else dates[dates < today]).max())
    if old and end < old[-1][1]:
        raise RuntimeError("Expanded ETF comparison date regressed")
    def expanded_snapshot():
        extra = []
        for symbol, code in (("2558.T", "25580"), ("1540.T", "15400")):
            extra.extend(rows_for_symbol(symbol, code, yf.download))
        combined = pd.concat([data, pd.DataFrame(extra, columns=COLUMNS)], ignore_index=True)
        check_synchronized(combined, end, assets)
        return combined
    data = build_with_retry(expanded_snapshot)
    report = {"start_date": start, "as_of": end, "assets": list(assets),
              "model": "INTEGER_LOTS_OPEN_WITH_ONE_WAY_COST",
              "real_money": False, "official_eligible": False,
              "results": simulate(data, end, assets, start, True)}
    from portfolio_candidate_research import run as run_grid
    run_grid(data, end, history_path)
    if old and paper.decode_payload(old[-1][3]) == report:
        return report
    with history_path.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow([kind, end, now.isoformat(), paper.encode_payload(report)])
    return report
