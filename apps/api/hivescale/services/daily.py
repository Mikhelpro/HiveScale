"""Daily baselines and the adjusted change between consecutive local days."""
from datetime import date, datetime, time, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from ..models import Apiary, DailySummary, Hive, Installation, Reading, SummaryDirty
from .weights import active_interventions, effective_at

ALGORITHM = "baseline-median-v1"
STABLE_RANGE_G = 1000  # a minute that moved more than this is not a resting baseline


def window(apiary: Apiary, day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.fromisoformat(apiary.baseline_start), ZoneInfo(apiary.timezone))
    start = start.astimezone(timezone.utc)
    return start, start + timedelta(minutes=apiary.baseline_minutes)


def local_day(apiary: Apiary, at: datetime) -> date:
    return at.astimezone(ZoneInfo(apiary.timezone)).date()


def mark_dirty(db, installation_id: str, days):
    rows = [{"installation_id": installation_id, "local_date": d} for d in set(days)]
    if rows:
        db.execute(insert(SummaryDirty).values(rows).on_conflict_do_nothing())


def _baseline(db, inst: Installation, apiary: Apiary, day: date):
    start, end = window(apiary, day)
    rows = db.scalars(select(Reading).where(
        Reading.installation_id == inst.id, Reading.observed_at >= start, Reading.observed_at < end)).all()
    good = [r for r in rows if r.gross_g is not None and r.range_g is not None and r.range_g <= STABLE_RANGE_G
            and r.valid_seconds * 2 >= r.window_s]
    minutes = len({int(r.observed_at.timestamp()) // 60 for r in good})
    value = round(median(r.gross_g for r in good)) if minutes >= apiary.baseline_min_valid else None
    return start, end, value, minutes, {r.calibration_version for r in good}


def compute_day(db, inst: Installation, apiary: Apiary, day: date, now: datetime) -> DailySummary:
    start, end, today, minutes, cal = _baseline(db, inst, apiary, day)
    pstart, pend, before, _, pcal = _baseline(db, inst, apiary, day - timedelta(days=1))
    observed = external = adjusted = None
    if now < end:
        status = "window_open"
    elif today is None:
        status = "insufficient_coverage"
    elif before is None:
        status = "no_previous_baseline"
    else:
        observed = today - before
        acts = active_interventions(db, inst.hive_id, pstart, end)
        during = [a for a in acts if any(a.started_at < e and effective_at(a) >= s for s, e in ((pstart, pend), (start, end)))]
        between = [a for a in acts if a not in during]
        if len(cal | pcal) != 1:
            status = "calibration_changed"
        elif any(a.category == "relocation" for a in acts):
            status = "relocated"
        elif during:
            status = "intervention_in_baseline"
        elif any(not a.mass_known and a.category not in ("inspection", "colony_event") for a in between):
            status = "unknown_intervention"
        else:
            external = sum(a.mass_delta_g or 0 for a in between)
            adjusted = observed - external
            status = "ok"
    values = dict(hive_id=inst.hive_id, baseline_g=today, baseline_at=start if today is not None else None,
                  valid_minutes=minutes, observed_change_g=observed, external_change_g=external,
                  adjusted_change_g=adjusted, status=status, algorithm=ALGORITHM, computed_at=now)
    db.execute(insert(DailySummary).values(installation_id=inst.id, local_date=day, **values)
               .on_conflict_do_update(index_elements=["installation_id", "local_date"], set_=values))
    return db.get(DailySummary, (inst.id, day), populate_existing=True)


def process_dirty(db, now: datetime, limit=200) -> int:
    """Recompute marked days and the day after each, whose comparison uses the changed baseline."""
    marked = db.scalars(select(SummaryDirty).order_by(SummaryDirty.local_date).limit(limit)
                        .with_for_update(skip_locked=True)).all()
    work: dict[str, set[date]] = {}
    for m in marked:
        work.setdefault(m.installation_id, set()).update((m.local_date, m.local_date + timedelta(days=1)))
    for inst_id, days in work.items():
        inst = db.get(Installation, inst_id)
        apiary = db.get(Apiary, db.get(Hive, inst.hive_id).apiary_id)
        for day in sorted(days):
            start, end = window(apiary, day)
            if start > now or inst.started_at >= end:
                continue
            compute_day(db, inst, apiary, day, now)
    for m in marked:
        # A window that is still filling stays marked and is recomputed when it closes.
        inst = db.get(Installation, m.installation_id)
        apiary = db.get(Apiary, db.get(Hive, inst.hive_id).apiary_id)
        if window(apiary, m.local_date)[1] <= now:
            db.execute(delete(SummaryDirty).where(SummaryDirty.installation_id == m.installation_id,
                                                  SummaryDirty.local_date == m.local_date))
    return len(marked)
