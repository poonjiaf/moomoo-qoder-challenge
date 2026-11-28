#!/usr/bin/env python3
"""Aggregate the QCA session snapshot into per-day credits and a markdown table.

Input is submission/evidence/qca_sessions_raw.json, captured from the Qoder
Cloud Agents API (list_sessions). The API returns credits, not tokens; this
table therefore reports credits and says so.
"""
from __future__ import annotations

import collections
import csv
import json
import pathlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parents[1]
EV = ROOT / "submission" / "evidence"
ET = ZoneInfo("America/New_York")


def main() -> int:
    raw = json.loads((EV / "qca_sessions_raw.json").read_text())
    days = collections.defaultdict(lambda: {"sessions": 0, "credits": 0.0, "active": 0.0, "agents": set(), "ids": []})
    for s in raw["sessions"]:
        utc = datetime.fromisoformat(s["created_at"].replace("Z", "+00:00"))
        et_date = utc.astimezone(ET).strftime("%Y-%m-%d")
        d = days[et_date]
        d["sessions"] += 1
        d["credits"] += float(s["credits"])
        d["active"] += float(s["active_seconds"])
        d["agents"].add(s["agent"])
        d["ids"].append(s["id"])

    rows = []
    for date in sorted(days):
        d = days[date]
        rows.append({
            "et_date": date,
            "sessions": d["sessions"],
            "credits": round(d["credits"], 2),
            "active_seconds": round(d["active"], 1),
            "agents": "; ".join(sorted(d["agents"])),
            "session_ids": " ".join(d["ids"]),
        })
    total = {
        "et_date": "TOTAL",
        "sessions": sum(r["sessions"] for r in rows),
        "credits": round(sum(r["credits"] for r in rows), 2),
        "active_seconds": round(sum(r["active_seconds"] for r in rows), 1),
        "agents": "",
        "session_ids": "",
    }
    out = EV / "qca_usage_by_day.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
        w.writerow(total)

    lines = ["| ET date | Sessions | Model credits | Active seconds |", "| --- | --- | --- | --- |"]
    for r in rows:
        lines.append(f"| {r['et_date']} | {r['sessions']} | {r['credits']:.2f} | {r['active_seconds']:.0f} |")
    lines.append(f"| **Total** | **{total['sessions']}** | **{total['credits']:.2f}** | **{total['active_seconds']:.0f}** |")
    (EV / "qca_usage_by_day.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())