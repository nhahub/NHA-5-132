from typing import Optional
from sqlalchemy.orm import Session
import db


def log_action(
    database: Session,
    actor: Optional[db.User],
    action: str,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    details: Optional[str] = None,
) -> None:
    """Persist an administrative audit log entry without exposing secrets."""
    entry = db.AuditLog(
        actor_user_id=actor.id if actor else None,
        actor_username=actor.username if actor else "system",
        action=action,
        target_type=target_type,
        target_id=str(target_id) if target_id is not None else None,
        details=details,
    )
    database.add(entry)
    database.commit()
