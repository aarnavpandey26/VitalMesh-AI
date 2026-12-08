"""
SQLite-appropriate transaction guards for workflow state transitions.

SQLite has no row-level locking (`SELECT ... FOR UPDATE` is a no-op), so a plain
"read status in Python, then write" sequence is vulnerable to TOCTOU races when
two requests act on the same transfer or purchase order.

`claim_status_transition` performs an atomic compare-and-swap:

    UPDATE <table> SET status = :new WHERE id = :id AND status IN (:expected)

- Exactly one concurrent caller can match the expected status; every other caller
  sees `rowcount == 0` and receives HTTP 409 Conflict.
- Because the UPDATE is the first write of the request, SQLite acquires its write
  lock here and subsequent reads reflect the serialized state (`db.expire_all()`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session


def claim_status_transition(
    db: Session,
    model: Any,
    obj_id: int,
    expected_statuses: Iterable[str],
    new_status: str,
) -> None:
    """Atomically transition `model(id=obj_id)` from `expected_statuses` to `new_status`."""
    expected = list(expected_statuses)
    try:
        updated = (
            db.query(model)
            .filter(model.id == obj_id, model.status.in_(expected))
            .update({model.status: new_status}, synchronize_session=False)
        )
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another update to this record is in progress. Please retry.",
        ) from exc

    if updated != 1:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This record was already processed by another request. Refresh and retry.",
        )

    db.expire_all()
