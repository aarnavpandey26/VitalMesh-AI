from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    po_number: Mapped[str] = mapped_column(String(36), unique=True, nullable=False, index=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    supplier_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    quantity_ordered: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    total_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    priority: Mapped[str] = mapped_column(String(24), nullable=False)
    ordered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    expected_delivery_date: Mapped[date] = mapped_column(Date, nullable=False)
    actual_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by_email: Mapped[str] = mapped_column(String(160), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    hospital = relationship("Hospital")
    supplier = relationship("Supplier")
    medicine = relationship("Medicine")


class TransferRequest(Base):
    __tablename__ = "transfer_requests"
    __table_args__ = (
        CheckConstraint("source_hospital_id != destination_hospital_id", name="ck_ext_diff_hospitals"),
        CheckConstraint("quantity_requested > 0", name="ck_ext_qty_requested_pos"),
        CheckConstraint("quantity_approved >= 0", name="ck_ext_qty_approved_non_neg"),
        CheckConstraint("quantity_reserved >= 0", name="ck_ext_qty_reserved_non_neg"),
        CheckConstraint("quantity_dispatched >= 0", name="ck_ext_qty_dispatched_non_neg"),
        CheckConstraint("quantity_received >= 0", name="ck_ext_qty_received_non_neg"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    transfer_code: Mapped[str] = mapped_column(String(36), unique=True, nullable=False, index=True)
    parent_request_group: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    rematch_parent_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("transfer_requests.id", ondelete="SET NULL"), nullable=True
    )
    source_hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    destination_hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_department_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    destination_department_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="SET NULL"), nullable=True, index=True
    )
    recipient_batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="SET NULL"), nullable=True
    )
    quantity_requested: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_approved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quantity_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quantity_dispatched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quantity_received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(28), nullable=False, index=True)
    urgency: Mapped[str] = mapped_column(String(24), nullable=False)
    distance_km: Mapped[float] = mapped_column(Float, nullable=False)
    estimated_transit_hours: Mapped[float] = mapped_column(Float, nullable=False)
    transport_cost_usd: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cold_chain_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    donor_expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    requested_by_email: Mapped[str] = mapped_column(String(160), nullable=False)
    approved_by_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    dispatched_by_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    received_by_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_history_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    source_hospital = relationship("Hospital", foreign_keys=[source_hospital_id])
    destination_hospital = relationship("Hospital", foreign_keys=[destination_hospital_id])
    source_department = relationship("Department", foreign_keys=[source_department_id])
    destination_department = relationship("Department", foreign_keys=[destination_department_id])
    medicine = relationship("Medicine")
    batch = relationship("InventoryBatch", foreign_keys=[batch_id])
    recipient_batch = relationship("InventoryBatch", foreign_keys=[recipient_batch_id])


class InternalTransfer(Base):
    """Persistent intra-hospital redistribution workflow with reservation & split-fulfilment support."""

    __tablename__ = "internal_transfers"
    __table_args__ = (
        CheckConstraint("source_department_id != destination_department_id", name="ck_internal_diff_depts"),
        CheckConstraint("quantity_requested > 0", name="ck_internal_qty_requested_pos"),
        CheckConstraint("quantity_approved >= 0", name="ck_internal_qty_approved_non_neg"),
        CheckConstraint("quantity_reserved >= 0", name="ck_internal_qty_reserved_non_neg"),
        CheckConstraint("quantity_dispatched >= 0", name="ck_internal_qty_dispatched_non_neg"),
        CheckConstraint("quantity_received >= 0", name="ck_internal_qty_received_non_neg"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    transfer_code: Mapped[str] = mapped_column(String(36), unique=True, nullable=False, index=True)
    parent_request_group: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    source_department_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    destination_department_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    recipient_batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("inventory_batches.id", ondelete="SET NULL"), nullable=True
    )
    quantity_requested: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_approved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quantity_reserved: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quantity_dispatched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quantity_received: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    urgency_score: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    match_score: Mapped[float] = mapped_column(Float, nullable=False, default=75.0)
    transfer_time_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    expiry_rescue_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    donor_expiry_date: Mapped[date] = mapped_column(Date, nullable=False)
    requested_by_email: Mapped[str] = mapped_column(String(160), nullable=False)
    approved_by_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    dispatched_by_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    received_by_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_history_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    hospital = relationship("Hospital")
    medicine = relationship("Medicine")
    source_department = relationship("Department", foreign_keys=[source_department_id])
    destination_department = relationship("Department", foreign_keys=[destination_department_id])
    batch = relationship("InventoryBatch", foreign_keys=[batch_id])
    recipient_batch = relationship("InventoryBatch", foreign_keys=[recipient_batch_id])


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    hospital_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_email: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    actor_role: Mapped[str] = mapped_column(String(40), nullable=False)
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="SUCCESS")
    details: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )

    hospital = relationship("Hospital")
