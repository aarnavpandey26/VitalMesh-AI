from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class DepartmentSafetyStock(Base):
    """Per-department safety stock policy (unique per department + medicine to prevent duplicate counting)."""

    __tablename__ = "department_safety_stocks"
    __table_args__ = (
        UniqueConstraint("department_id", "medicine_id", name="uq_dept_medicine_safety_stock"),
        CheckConstraint("min_safety_stock >= 0", name="ck_dept_safety_stock_non_negative"),
        CheckConstraint("par_level >= 0", name="ck_dept_par_level_non_negative"),
        Index("ix_dept_safety_hospital_med", "hospital_id", "medicine_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    department_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    min_safety_stock: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    par_level: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    department = relationship("Department")
    medicine = relationship("Medicine")


class InventoryBatch(Base):
    __tablename__ = "inventory_batches"
    __table_args__ = (
        CheckConstraint("quantity_on_hand >= 0", name="ck_batch_qty_non_negative"),
        CheckConstraint("initial_quantity >= 0", name="ck_batch_initial_qty_non_negative"),
        CheckConstraint("reorder_threshold >= 0", name="ck_batch_reorder_non_negative"),
        Index("ix_batch_hospital_expiry", "hospital_id", "expiry_date"),
        Index("ix_batch_hospital_medicine", "hospital_id", "medicine_id"),
        Index("ix_batch_dept_med_expiry", "department_id", "medicine_id", "expiry_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    department_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    supplier_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_number: Mapped[str] = mapped_column(String(48), unique=True, nullable=False, index=True)
    quantity_on_hand: Mapped[int] = mapped_column(Integer, nullable=False)
    initial_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    reorder_threshold: Mapped[int] = mapped_column(Integer, nullable=False)
    par_level: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    manufactured_date: Mapped[date] = mapped_column(Date, nullable=False)
    expiry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)

    hospital = relationship("Hospital")
    department = relationship("Department")
    medicine = relationship("Medicine")
    supplier = relationship("Supplier")


class DailyConsumption(Base):
    __tablename__ = "daily_consumption_records"
    __table_args__ = (
        CheckConstraint("units_consumed >= 0", name="ck_consumption_non_negative"),
        Index("ix_consumption_hospital_date", "hospital_id", "record_date"),
        Index("ix_consumption_hospital_med_date", "hospital_id", "medicine_id", "record_date"),
        Index("ix_consumption_hosp_dept_med_date", "hospital_id", "department_id", "medicine_id", "record_date"),
        Index("ix_consumption_dept_date", "department_id", "record_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    department_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    medicine_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("medicines.id", ondelete="CASCADE"), nullable=False, index=True
    )
    record_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    units_consumed: Mapped[int] = mapped_column(Integer, nullable=False)
    opening_stock: Mapped[int] = mapped_column(Integer, nullable=False)
    closing_stock: Mapped[int] = mapped_column(Integer, nullable=False)
    stockout_occurred: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
