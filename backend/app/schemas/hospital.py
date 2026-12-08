from datetime import date

from pydantic import BaseModel, ConfigDict

from app.schemas.inventory import ConsumptionPoint, FefoBatchSummary


class DepartmentSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    hospital_id: int
    code: str
    name: str
    specialty: str
    bed_count: int
    demand_multiplier: float
    is_critical_care: bool
    active_batch_count: int = 0
    total_units_on_hand: int = 0
    total_safety_stock: int = 0
    low_or_critical_batches: int = 0
    units_consumed_30d: int = 0


class DepartmentMedicineRow(BaseModel):
    medicine_id: int
    ndc_code: str
    medicine_name: str
    category: str
    strength: str
    dosage_form: str
    unit_of_measure: str
    criticality: str
    total_quantity: int
    unexpired_quantity: int
    expired_quantity: int
    min_safety_stock: int
    par_level: int
    avg_daily_consumption: float
    predicted_days_remaining: float | None
    earliest_expiry_date: date | None
    status: str
    batches: list[FefoBatchSummary]


class DepartmentDetailResponse(BaseModel):
    department: DepartmentSummary
    hospital_code: str
    hospital_name: str
    medicines: list[DepartmentMedicineRow]
    consumption_trend_90d: list[ConsumptionPoint]


class DepartmentBrief(BaseModel):
    id: int
    code: str
    name: str
    specialty: str
    is_critical_care: bool


class AvailabilityMatrixRow(BaseModel):
    medicine_id: int
    ndc_code: str
    medicine_name: str
    category: str
    strength: str
    dosage_form: str
    criticality: str
    department_quantities: dict[str, int]
    department_safety_stocks: dict[str, int]
    hospital_total_quantity: int
    hospital_unexpired_quantity: int
    hospital_min_safety_stock: int
    avg_daily_consumption: float
    predicted_days_remaining: float | None
    status: str


class DepartmentAvailabilityMatrixResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    departments: list[DepartmentBrief]
    rows: list[AvailabilityMatrixRow]


class HospitalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    tier: str
    city: str
    state: str
    region: str
    latitude: float
    longitude: float
    bed_capacity: int
    is_cold_chain_hub: bool
    department_count: int = 0
    distance_from_active_km: float | None = None
    estimated_transit_hours: float | None = None


class HospitalDetailRead(HospitalRead):
    departments: list[DepartmentSummary] = []
