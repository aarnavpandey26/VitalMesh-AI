"""
Shared SQLAlchemy query helpers for inventory reservations and batch availability.
Centralizes reservation aggregation so forecasting, redistribution, and expiry
rescue never drift on reserved-stock math.
"""

from __future__ import annotations

from collections import defaultdict

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import InternalTransfer, TransferRequest


def get_active_reservations_by_batch(
    db: Session,
    hospital_id: int,
    *,
    department_id: int | None = None,
    include_internal: bool = True,
    exclude_transfer_id: int | None = None,
    exclude_external_transfer_id: int | None = None,
) -> dict[int, int]:
    """Sum active APPROVED reservations across intra-hospital and inter-hospital transfers."""
    totals: dict[int, int] = defaultdict(int)

    if include_internal:
        q_int = db.query(
            InternalTransfer.batch_id.label("batch_id"),
            func.coalesce(func.sum(InternalTransfer.quantity_reserved), 0).label("reserved"),
        ).filter(
            InternalTransfer.hospital_id == hospital_id,
            InternalTransfer.status == "APPROVED",
            InternalTransfer.quantity_reserved > 0,
        )
        if department_id is not None:
            q_int = q_int.filter(InternalTransfer.source_department_id == department_id)
        if exclude_transfer_id is not None:
            q_int = q_int.filter(InternalTransfer.id != exclude_transfer_id)
        for row in q_int.group_by(InternalTransfer.batch_id).all():
            totals[row.batch_id] += int(row.reserved or 0)

    q_ext = db.query(
        TransferRequest.batch_id.label("batch_id"),
        func.coalesce(func.sum(TransferRequest.quantity_reserved), 0).label("reserved"),
    ).filter(
        TransferRequest.source_hospital_id == hospital_id,
        TransferRequest.status == "APPROVED",
        TransferRequest.quantity_reserved > 0,
        TransferRequest.batch_id.isnot(None),
    )
    if department_id is not None:
        q_ext = q_ext.filter(TransferRequest.source_department_id == department_id)
    if exclude_external_transfer_id is not None:
        q_ext = q_ext.filter(TransferRequest.id != exclude_external_transfer_id)
    for row in q_ext.group_by(TransferRequest.batch_id).all():
        if row.batch_id is not None:
            totals[row.batch_id] += int(row.reserved or 0)

    return dict(totals)
