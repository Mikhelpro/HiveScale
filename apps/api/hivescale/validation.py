"""Compares stored readings with reference masses placed by hand (acceptance 18). It reads, never writes.

The CSV has one row per placement: start,end,position,reference_g with ISO times including the offset.
Positions: center, left_rear, left_front, right_rear, right_front, or fixed for a load left in place for days.
Reference 0 rows (empty platform) are used as the zero."""
import csv
from datetime import datetime
from statistics import mean, pstdev

from sqlalchemy import select

from .models import Reading

CORNERS = ("left_rear", "left_front", "right_rear", "right_front")


def load(path) -> list[dict]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        for n, r in enumerate(csv.DictReader(f), 2):
            try:
                a, b = datetime.fromisoformat(r["start"].strip()), datetime.fromisoformat(r["end"].strip())
                row = {"start": a, "end": b, "position": r["position"].strip(), "reference_g": int(r["reference_g"])}
            except (KeyError, ValueError) as e:
                raise SystemExit(f"Row {n}: {e}")
            if a.tzinfo is None or b <= a or row["position"] not in ("center", "fixed", *CORNERS):
                raise SystemExit(f"Row {n}: times need an offset, end must follow start, and the position must be known")
            rows.append(row)
    return rows


def report(db, device_id: str, rows: list[dict]) -> dict:
    measured = []
    for r in rows:
        got = db.execute(select(Reading.observed_at, Reading.gross_g, Reading.calibration_version).where(
            Reading.device_id == device_id, Reading.observed_at > r["start"], Reading.observed_at <= r["end"],
            Reading.gross_g.is_not(None)).order_by(Reading.observed_at)).all()
        if got:
            measured.append({**r, "minutes": len(got), "mean_g": mean(g.gross_g for g in got), "low_g": min(g.gross_g for g in got),
                             "high_g": max(g.gross_g for g in got), "calibration": sorted({g.calibration_version for g in got})})
    zeros = [m["mean_g"] for m in measured if m["reference_g"] == 0]
    zero = mean(zeros) if zeros else None
    groups: dict[tuple, list] = {}
    for m in measured:
        if m["reference_g"] and m["position"] != "fixed":
            groups.setdefault((m["reference_g"], m["position"]), []).append(m["mean_g"] - (zero or 0) - m["reference_g"])
    placements = [{"reference_g": ref, "position": pos, "placements": len(e), "error_g": round(mean(e)),
                   "repeatability_g": round(pstdev(e)) if len(e) > 1 else None} for (ref, pos), e in sorted(groups.items())]
    fixed = [{"reference_g": m["reference_g"], "minutes": m["minutes"], "error_g": round(m["mean_g"] - (zero or 0) - m["reference_g"]),
              "peak_to_peak_g": m["high_g"] - m["low_g"], "covers_24h": (m["end"] - m["start"]).total_seconds() >= 86400}
             for m in measured if m["position"] == "fixed" and m["reference_g"]]
    seen = {p["position"] for p in placements}
    missing = [p for p in ("center", *CORNERS) if p not in seen]
    if zero is None:
        missing.append("empty platform")
    if not any(f["covers_24h"] for f in fixed):
        missing.append("fixed load for 24 hours")
    if len({c for m in measured for c in m["calibration"]}) > 1:
        missing.append("one calibration throughout")
    return {"device": device_id, "zero_g": zero and round(zero), "rows_without_readings": len(rows) - len(measured),
            "placements": placements, "fixed": fixed,
            "corner_spread_g": max(p["error_g"] for p in placements) - min(p["error_g"] for p in placements) if placements else None,
            "still_missing": missing}
