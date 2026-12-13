from ..models import AuditLog


def audit(db, org_id, actor_id, action, target, **detail):
    db.add(AuditLog(org_id=org_id, actor_id=actor_id, action=action, target=target, detail=detail))
