"""Fixed candidate grid for prospective, independent paper research."""
import csv
import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import paper_control_plane_ai as paper

START = "2026-12-29"
KIND = "ALLOCATION_RESEARCH_V1"
WINDOWS = (5, 10, 20, 60)
ALLOCATIONS = (0.05, 0.10, 0.15, 0.25)


def registry():
    return [{"window": window, "allocation": allocation}
            for window in WINDOWS for allocation in ALLOCATIONS]


def run(history_path=paper.HISTORY):
    candidates = registry()
    encoded = json.dumps(candidates, sort_keys=True, separators=(",", ":"))
    report = {
        "scope": "PAPER_RESEARCH_REGISTRATION",
        "start_date": START,
        "candidate_count": len(candidates),
        "registry_sha256": hashlib.sha256(encoded.encode()).hexdigest(),
        "candidates": candidates,
        "status": "REGISTERED_AWAITING_EVALUATOR",
        "real_money": False,
        "official_eligible": False,
    }
    history_path = Path(history_path)
    for row in paper.read_history(history_path):
        if len(row) >= 4 and row[0] == KIND:
            old = paper.decode_payload(row[3])
            if old and old.get("registry_sha256") == report["registry_sha256"]:
                return old
            raise RuntimeError("Registered candidate grid changed")
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    if now.date().isoformat() >= START:
        raise RuntimeError("Registration deadline passed")
    with history_path.open("a", encoding="utf-8", newline="") as stream:
        csv.writer(stream, lineterminator="\n").writerow(
            [KIND, START, now.isoformat(), paper.encode_payload(report)]
        )
    return report


def evaluate_registered(prices_path=paper.PRICES, history_path=paper.HISTORY):
    import pandas as pd
    import multi_etf_research as multi
    registration = run(history_path)
    data = pd.read_csv(prices_path, dtype={"Code": str})
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    today = now.date().isoformat()
    dates = data.loc[data.Code == "13210", "Date"]
    completed = dates[dates <= today] if now.hour >= 16 else dates[dates < today]
    if completed.empty:
        return None
    end = str(completed.max())
    kind = "ALLOCATION_RESULTS_V1"
    old = [r for r in paper.read_history(history_path) if len(r)>=4 and r[0]==kind]
    if old and end < old[-1][1]:
        raise RuntimeError("Allocation evaluation date regressed")
    results = []
    for candidate in registration["candidates"]:
        value = multi.simulate(data,end,("13210",),START,True,
                               window=candidate["window"],max_weight=candidate["allocation"],
                               use_gateway=True)["1321_only"]
        results.append({"candidate": candidate, "result": value})
    report = {"registry_sha256": registration["registry_sha256"], "start": START,
              "as_of": end, "results": results, "real_money": False,
              "official_eligible": False}
    if old and paper.decode_payload(old[-1][3]) == report:
        return report
    with Path(history_path).open("a",encoding="utf-8",newline="") as stream:
        csv.writer(stream,lineterminator="\n").writerow([kind,end,now.isoformat(),paper.encode_payload(report)])
    return report
