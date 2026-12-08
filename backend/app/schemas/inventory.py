from datetime import date, datetime

from pydantic import BaseModel, Field, model_validator


class InventoryBatchRead(BaseModel):
    id: int
    batch_number: str
    hospital_id: int
    hospital_code: str
    department_id: int
    department_code: str
    department_name: str
    medicine_id: int
    medicine_name: str
    strength: str
    dosage_form: str
    ndc_code: str
    therapeutic_class: str
    criticality: str
    storage_requirement: str
    supplier_id: int
    supplier_name: str
    quantity_on_hand: int
    initial_quantity: int
    reorder_threshold: int
    par_level: int
    unit_cost_usd: float
    total_value_usd: float
    manufactured_date: date
    expiry_date: date
    days_until_expiry: int
    received_at: datetime
    status: str


class FefoBatchSummary(BaseModel):
    id: int
    batch_number: str
    department_id: int
    department_code: str
    department_name: str
    supplier_id: int
    supplier_name: str
    quantity_on_hand: int
    unit_cost_usd: float
    manufactured_date: date
    expiry_date: date
    days_until_expiry: int
    is_expired: bool
    status: str


class DepartmentStockSlice(BaseModel):
    department_id: int
    department_code: str
    department_name: str
    total_quantity: int
    unexpired_quantity: int
    expired_quantity: int
    min_safety_stock: int
    par_level: int
    avg_daily_consumption: float
    predicted_days_remaining: float | None
    batch_count: int
    earliest_expiry_date: date | None
    status: str


class HospitalMedicineInventoryItem(BaseModel):
    medicine_id: int
    ndc_code: str
    medicine_name: str
    generic_name: str
    category: str
    strength: str
    dosage_form: str
    unit_of_measure: str
    criticality: str
    storage_requirement: str
    unit_cost_usd: float
    total_quantity: int
    available_unexpired_quantity: int
    expired_quantity: int
    total_value_usd: float
    min_safety_stock: int
    avg_daily_consumption: float
    predicted_days_remaining: float | None
    earliest_expiry_date: date | None
    earliest_days_until_expiry: int | None
    status: str
    batch_numbers: list[str]
    batches: list[FefoBatchSummary]
    departments: list[DepartmentStockSlice]


class HospitalInventorySummaryResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    total_medicines: int
    total_batches: int
    total_units: int
    total_value_usd: float
    status_counts: dict[str, int]
    categories: list[str]
    items: list[HospitalMedicineInventoryItem]


class InventoryBatchCreate(BaseModel):
    department_id: int
    medicine_id: int
    supplier_id: int
    batch_number: str = Field(..., min_length=3, max_length=48)
    quantity_on_hand: int = Field(..., ge=0)
    unit_cost_usd: float = Field(..., gt=0)
    manufactured_date: date
    expiry_date: date
    min_safety_stock: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def validate_dates(self):
        if self.expiry_date <= self.manufactured_date:
            raise ValueError("expiry_date must be after manufactured_date")
        return self


class InventoryBatchUpdate(BaseModel):
    department_id: int | None = None
    supplier_id: int | None = None
    batch_number: str | None = Field(default=None, min_length=3, max_length=48)
    quantity_on_hand: int | None = Field(default=None, ge=0)
    unit_cost_usd: float | None = Field(default=None, gt=0)
    manufactured_date: date | None = None
    expiry_date: date | None = None
    min_safety_stock: int | None = Field(default=None, ge=0)


class FefoDispenseRequest(BaseModel):
    department_id: int
    medicine_id: int
    units: int = Field(..., gt=0)
    notes: str | None = Field(default=None, max_length=240)


class FefoDeductionLine(BaseModel):
    batch_id: int
    batch_number: str
    expiry_date: date
    units_deducted: int
    remaining_quantity: int


class FefoDispenseResponse(BaseModel):
    department_id: int
    department_code: str
    medicine_id: int
    medicine_name: str
    units_dispensed: int
    remaining_department_unexpired_stock: int
    deductions: list[FefoDeductionLine]


class DepartmentSafetyStockUpdate(BaseModel):
    min_safety_stock: int = Field(..., ge=0)
    par_level: int | None = Field(default=None, ge=0)


class CsvImportRowError(BaseModel):
    row_number: int
    batch_number: str | None = None
    error: str


class CsvImportResponse(BaseModel):
    created_count: int
    skipped_count: int
    errors: list[CsvImportRowError]


class ConsumptionPoint(BaseModel):
    record_date: date
    total_units_consumed: int
    stockout_events: int


class ConsumptionHistoryResponse(BaseModel):
    hospital_id: int
    hospital_name: str
    days: int
    medicine_id: int | None = None
    department_id: int | None = None
    total_units_consumed: int
    avg_daily_units: float
    total_stockout_events: int
    series: list[ConsumptionPoint]


class DailyConsumptionRecordRequest(BaseModel):
    department_id: int
    medicine_id: int
    record_date: date
    units_consumed: int = Field(..., ge=0)
    stockout_occurred: bool = False


class DailyConsumptionRecordResponse(BaseModel):
    department_id: int
    department_code: str
    medicine_id: int
    medicine_name: str
    record_date: date
    units_consumed: int
    stockout_occurred: bool
    action: str


class ConsumptionCsvImportResponse(BaseModel):
    upserted_count: int
    skipped_count: int
    errors: list[CsvImportRowError]
