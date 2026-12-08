from datetime import date, datetime

from pydantic import BaseModel, Field


class StatusHistoryEvent(BaseModel):
    status: str
    actor_email: str
    actor_role: str
    note: str
    timestamp: str


class DonorProtectionBreakdown(BaseModel):
    donor_usable_stock: int
    forecast_donor_demand_protected: int
    min_safety_stock_protected: int
    emergency_reserve_protected: int
    existing_reservations_protected: int
    total_protected_floor: int
    transferable_surplus: int


class DonorMatchOption(BaseModel):
    source_department_id: int
    source_department_code: str
    source_department_name: str
    batch_id: int
    batch_number: str
    expiry_date: date
    days_until_expiry: int
    batch_available_unreserved: int
    recipient_safe_consumable_cap: int | None
    recommended_allocation_units: int
    expiry_rescue_flag: bool
    transfer_time_minutes: int
    match_score: float
    score_breakdown: dict[str, float]
    donor_protection: DonorProtectionBreakdown


class RedistributionRecommendation(BaseModel):
    id: str
    medicine_id: int
    ndc_code: str
    medicine_name: str
    strength: str
    dosage_form: str
    criticality: str
    destination_department_id: int
    destination_department_code: str
    destination_department_name: str
    recipient_usable_stock: int
    recipient_forecast_daily: float
    recipient_days_of_supply: float | None
    recipient_predicted_stockout_date: date | None
    recipient_urgency_score: int
    recipient_deficit_units: int
    total_coverable_internally: int
    coverage_pct: float
    requires_split_fulfilment: bool
    external_fallback_needed_units: int
    donors: list[DonorMatchOption]
    reason: str


class InternalTransferRead(BaseModel):
    id: int
    transfer_code: str
    parent_request_group: str | None
    hospital_id: int
    medicine_id: int
    medicine_name: str
    strength: str
    dosage_form: str
    ndc_code: str
    criticality: str
    source_department_id: int
    source_department_code: str
    source_department_name: str
    destination_department_id: int
    destination_department_code: str
    destination_department_name: str
    batch_id: int
    batch_number: str
    recipient_batch_id: int | None
    quantity_requested: int
    quantity_approved: int
    quantity_reserved: int
    quantity_dispatched: int
    quantity_received: int
    status: str
    urgency_score: int
    match_score: float
    transfer_time_minutes: int
    expiry_rescue_flag: bool
    donor_expiry_date: date
    requested_by_email: str
    approved_by_email: str | None
    dispatched_by_email: str | None
    received_by_email: str | None
    reason: str
    rejection_reason: str | None
    status_history: list[StatusHistoryEvent]
    requested_at: datetime
    updated_at: datetime


class InternalTransfersDashboardResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    recommended_plans_count: int
    total_rebalanceable_units: int
    split_plans_count: int
    active_requests_count: int
    total_reserved_units: int
    completed_transfers_count: int
    recommendations: list[RedistributionRecommendation]
    transfers: list[InternalTransferRead]


class InternalTransferCreateRequest(BaseModel):
    medicine_id: int
    source_department_id: int
    destination_department_id: int
    batch_id: int
    quantity_requested: int = Field(..., gt=0)
    reason: str = Field(..., min_length=5, max_length=320)


class SplitAllocationLeg(BaseModel):
    source_department_id: int
    batch_id: int
    quantity_requested: int = Field(..., gt=0)


class SplitInternalTransferCreateRequest(BaseModel):
    medicine_id: int
    destination_department_id: int
    allocations: list[SplitAllocationLeg] = Field(..., min_length=1)
    reason: str = Field(..., min_length=5, max_length=320)


class ApproveTransferRequest(BaseModel):
    quantity_approved: int | None = Field(default=None, gt=0)
    note: str | None = Field(default=None, max_length=240)


class RejectTransferRequest(BaseModel):
    rejection_reason: str = Field(..., min_length=3, max_length=240)


class DispatchTransferRequest(BaseModel):
    note: str | None = Field(default=None, max_length=240)


class ReceiveTransferRequest(BaseModel):
    quantity_received: int | None = Field(default=None, gt=0)
    note: str | None = Field(default=None, max_length=240)


class CompleteTransferRequest(BaseModel):
    note: str | None = Field(default=None, max_length=240)


class ForecastImpactSnapshot(BaseModel):
    donor_department_code: str
    donor_usable_stock: int
    donor_days_of_supply: float | None
    donor_urgency_score: int
    donor_stockout_within_horizon: bool
    recipient_department_code: str
    recipient_usable_stock: int
    recipient_days_of_supply: float | None
    recipient_urgency_score: int
    recipient_stockout_within_horizon: bool


class InternalTransferActionResponse(BaseModel):
    transfer: InternalTransferRead
    forecast_impact: ForecastImpactSnapshot
