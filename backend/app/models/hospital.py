from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Hospital(Base):
    __tablename__ = "hospitals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(24), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    tier: Mapped[str] = mapped_column(String(64), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    bed_capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    is_cold_chain_hub: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    departments: Mapped[list["Department"]] = relationship(
        "Department", back_populates="hospital", cascade="all, delete-orphan"
    )
    users: Mapped[list["UserAccount"]] = relationship(
        "UserAccount", back_populates="hospital", cascade="all, delete-orphan"
    )


class Department(Base):
    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("hospital_id", "code", name="uq_department_hospital_code"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(24), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    specialty: Mapped[str] = mapped_column(String(80), nullable=False)
    bed_count: Mapped[int] = mapped_column(Integer, nullable=False)
    demand_multiplier: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    is_critical_care: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    hospital: Mapped["Hospital"] = relationship("Hospital", back_populates="departments")


class UserAccount(Base):
    __tablename__ = "user_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(160), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    role: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    hospital_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=True, index=True
    )
    assigned_department_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    hospital: Mapped["Hospital | None"] = relationship("Hospital", back_populates="users")
    assigned_department: Mapped["Department | None"] = relationship(
        "Department", foreign_keys=[assigned_department_id]
    )
    hospital_assignments: Mapped[list["UserHospitalAssignment"]] = relationship(
        "UserHospitalAssignment",
        back_populates="user",
        cascade="all, delete-orphan",
    )


class UserHospitalAssignment(Base):
    __tablename__ = "user_hospital_assignments"
    __table_args__ = (UniqueConstraint("user_id", "hospital_id", name="uq_user_hospital_assignment"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hospital_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("hospitals.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    user: Mapped["UserAccount"] = relationship("UserAccount", back_populates="hospital_assignments")
    hospital: Mapped["Hospital"] = relationship("Hospital")
