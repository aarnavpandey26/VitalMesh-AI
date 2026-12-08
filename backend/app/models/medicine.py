from sqlalchemy import Boolean, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Medicine(Base):
    __tablename__ = "medicines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    ndc_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    generic_name: Mapped[str] = mapped_column(String(160), nullable=False)
    strength: Mapped[str] = mapped_column(String(64), nullable=False)
    therapeutic_class: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    dosage_form: Mapped[str] = mapped_column(String(64), nullable=False)
    unit_of_measure: Mapped[str] = mapped_column(String(32), nullable=False)
    criticality: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    storage_requirement: Mapped[str] = mapped_column(String(40), nullable=False)
    unit_cost_usd: Mapped[float] = mapped_column(Float, nullable=False)
    default_reorder_days: Mapped[int] = mapped_column(Integer, nullable=False)
    shelf_life_days: Mapped[int] = mapped_column(Integer, nullable=False)


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    code: Mapped[str] = mapped_column(String(24), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    avg_lead_time_days: Mapped[float] = mapped_column(Float, nullable=False)
    min_lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    max_lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    on_time_reliability: Mapped[float] = mapped_column(Float, nullable=False)
    cold_chain_capable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    contact_email: Mapped[str] = mapped_column(String(160), nullable=False)
    contract_tier: Mapped[str] = mapped_column(String(32), nullable=False)
