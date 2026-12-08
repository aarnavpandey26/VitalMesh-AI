from datetime import date

from pydantic import BaseModel, Field


class RescueRecipientRecommendation(BaseModel):
    recipient_type: str  # "INTERNAL_DEPARTMENT" | "EXTERNAL_HOSPITAL"
    target_hospital_id: int
    target_hospital_code: str
    target_hospital_name: str
    target_department_id: int | None = None
    target_department_code: str | None = None
    target_department_name: str | None = None
    recommended_transfer_qty: int
    recipient_daily_consumption: float
    recipient_existing_earlier_stock: int
    recipient_absorption_capacity: int
    transit_time_label: str
    estimated_transit_hours: float
    transport_cost_usd: float
    cold_chain_compatible: bool
    selection_reason: str


class BatchExpiryRiskItem(BaseModel):
    batch_id: int
    batch_number: str
    medicine_id: int
    medicine_name: str
    strength: str
    dosage_form: str
    ndc_code: str
    criticality: str
    storage_requirement: str
    cold_chain_required: bool
    department_id: int
    department_code: str
    department_name: str
    remaining_quantity: int
    reserved_quantity: int
    unreserved_quantity: int
    unit_cost_usd: float
    expiry_date: date
    days_until_expiry: int
    wastage_type: str  # "ACTUAL_WASTAGE" | "PREDICTED_WASTAGE" | "LOW_RISK"
    earlier_competing_batches_count: int
    earlier_competing_units: int
    forecast_consumption_before_expiry: int
    predicted_unused_at_expiry: int
    actual_expired_units: int
    predicted_wastage_value_usd: float
    actual_wastage_value_usd: float
    donor_safety_stock_cap: int
    recoverable_units: int
    rescue_feasible: bool
    rescue_score: int
    score_breakdown: dict[str, float]
    risk_tier: str  # "CRITICAL" | "HIGH" | "MODERATE" | "LOW"
    status: str
    recommended_action: str
    recommended_recipient: RescueRecipientRecommendation | None = None


class ExpiryTimelineBucket(BaseModel):
    bucket_key: str
    label: str
    batch_count: int
    predicted_unused_units: int
    actual_expired_units: int
    recoverable_units: int
    value_at_risk_usd: float


class DepartmentExpiryBreakdown(BaseModel):
    department_id: int
    department_code: str
    department_name: str
    batches_flagged: int
    predicted_unused_units: int
    actual_expired_units: int
    recoverable_units: int
    predicted_value_at_risk_usd: float
    actual_wastage_value_usd: float


class PredictiveExpiryRescueResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    window_days: int
    batches_at_risk: int
    expired_batches: int
    expiring_30d_batches: int
    total_predicted_units_at_risk: int
    total_actual_expired_units: int
    total_predicted_value_at_risk_usd: float
    total_actual_wastage_value_usd: float
    total_value_at_risk_usd: float
    total_recoverable_units: int
    internal_recoverable_units: int
    external_recoverable_units: int
    risk_counts: dict[str, int]
    expiry_timeline: list[ExpiryTimelineBucket]
    department_breakdown: list[DepartmentExpiryBreakdown]
    items: list[BatchExpiryRiskItem]


class OutboundExpiryRescueProposalRequest(BaseModel):
    destination_hospital_id: int
    medicine_id: int
    batch_id: int
    quantity_requested: int = Field(..., gt=0)
    reason: str = Field(..., min_length=5, max_length=320)
