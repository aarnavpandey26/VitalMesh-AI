from pydantic import BaseModel, ConfigDict, Field


class MedicineCreate(BaseModel):
    ndc_code: str = Field(..., min_length=3, max_length=32)
    name: str = Field(..., min_length=2, max_length=160)
    generic_name: str = Field(..., min_length=2, max_length=160)
    strength: str = Field(..., min_length=1, max_length=64)
    therapeutic_class: str = Field(..., min_length=2, max_length=80)
    dosage_form: str = Field(..., min_length=2, max_length=64)
    unit_of_measure: str = Field(default="unit", min_length=1, max_length=32)
    criticality: str = Field(default="MEDIUM", pattern="^(CRITICAL|HIGH|MEDIUM|STANDARD)$")
    storage_requirement: str = Field(
        default="AMBIENT", pattern="^(AMBIENT|REFRIGERATED_2_8C|FROZEN_MINUS_20C)$"
    )
    unit_cost_usd: float = Field(..., gt=0)
    default_reorder_days: int = Field(default=14, ge=1, le=90)
    shelf_life_days: int = Field(default=365, ge=30, le=3650)


class MedicineCatalogItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    ndc_code: str
    name: str
    generic_name: str
    strength: str
    therapeutic_class: str
    dosage_form: str
    unit_of_measure: str
    criticality: str
    storage_requirement: str
    unit_cost_usd: float
    default_reorder_days: int
    shelf_life_days: int
    hospital_units_on_hand: int = 0
    hospital_batch_count: int = 0
    hospital_avg_daily_use_30d: float = 0.0
    estimated_days_of_supply: float | None = None


class SupplierRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    city: str
    state: str
    latitude: float
    longitude: float
    avg_lead_time_days: float
    min_lead_time_days: int
    max_lead_time_days: int
    on_time_reliability: float
    cold_chain_capable: bool
    contact_email: str
    contract_tier: str
    distance_to_hospital_km: float
    estimated_transit_hours: float
    active_batches_supplied: int = 0
