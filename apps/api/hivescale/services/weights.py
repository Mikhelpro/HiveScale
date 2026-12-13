"""Gross, empty-equipment and net mass. Net is derived on read, so a late tare acknowledgement or a
corrected intervention never requires rewriting measurements."""
from sqlalchemy import select

from ..models import Installation, Intervention, Reading, Tare


def effective_at(act: Intervention):
    """External mass counts from the end of the visit. Until then the interval is contaminated."""
    return act.ended_at or act.started_at


def active_interventions(db, hive_id, since=None, until=None) -> list[Intervention]:
    q = select(Intervention).where(Intervention.hive_id == hive_id, Intervention.replaced_by.is_(None),
                                   Intervention.voided_at.is_(None))
    if until is not None:
        q = q.where(Intervention.started_at < until)
    rows = sorted(db.scalars(q), key=effective_at)
    return [a for a in rows if since is None or effective_at(a) >= since]


class EquipmentTimeline:
    """Empty-equipment mass of one installation over time: the tare the board reported with the
    reading, plus dry equipment added or removed since that tare was measured."""

    def __init__(self, db, installation: Installation):
        self.tares = {t.version: t for t in
                      db.scalars(select(Tare).where(Tare.installation_id == installation.id))}
        self.changes = [a for a in active_interventions(db, installation.hive_id, installation.started_at)
                        if a.equipment_delta_g is not None]

    def empty_g(self, tare_version: int, at) -> int | None:
        tare = self.tares.get(tare_version)
        if tare is None or at is None:
            return None
        return tare.mass_g + sum(a.equipment_delta_g for a in self.changes if tare.effective_at < effective_at(a) <= at)

    def net_g(self, r: Reading) -> int | None:
        empty = self.empty_g(r.tare_version, r.observed_at)
        # Negative net is kept: it is a diagnostic signal.
        return None if r.gross_g is None or empty is None else r.gross_g - empty
