from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.redistribution import StatusHistoryEvent


class ShareableMedicineSurplus(BaseModel):
    """Strictly exposes ONLY transferable surplus to external hospitals (never raw internal stock)."""

    medicine_id: int
    ndc_code: str
    medicine_name: str
    strength: str
    dosage_form: str
    category: str
    criticality: str
    storage_requirement: str
    cold_chain_required: bool
    shareable_surplus_units: int
    earliest_expiry_date: date | None


class NetworkHospitalDirectoryNode(BaseModel):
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
    is_active_hospital: bool
    distance_from_active_km: float
    estimated_transit_hours: float
    ambient_transport_cost_usd: float
    cold_chain_transport_cost_usd: float
    reliability_score_pct: float
    completed_transfers_count: int
    inventory_last_updated_at: datetime | None
    freshness_label: str
    shareable_medicines_count: int
    total_shareable_surplus_units: int
    shareable_medicines: list[ShareableMedicineSurplus]
    demo_account_id: int | None = None
    demo_account_name: str | None = None
    demo_account_role: str | None = None


class HospitalNetworkDirectoryResponse(BaseModel):
    active_hospital_code: str
    active_hospital_name: str
    total_hospitals: int
    total_network_beds: int
    cold_chain_hubs: int
    total_network_shareable_units: int
    nodes: list[NetworkHospitalDirectoryNode]


class ExternalDonorProposal(BaseModel):
    source_hospital_id: int
    source_hospital_code: str
    source_hospital_name: str
    source_city: str
    source_department_id: int
    source_department_code: str
    batch_id: int
    batch_number: str
    donor_expiry_date: date
    days_until_expiry: int
    transferable_surplus_units: int
    allocated_units: int
    distance_km: float
    estimated_transit_hours: float
    transport_cost_usd: float
    cold_chain_required: bool
    cold_chain_compatible: bool
    expiry_rescue_flag: bool
    hospital_reliability_pct: float
    match_score: float
    score_breakdown: dict[str, float]
    selection_reason: str


class RejectedDonorExplanation(BaseModel):
    hospital_id: int
    hospital_code: str
    hospital_name: str
    city: str
    distance_km: float
    reason_code: str
    explanation: str


class UnresolvedShortageExchangePlan(BaseModel):
    id: str
    medicine_id: int
    ndc_code: str
    medicine_name: str
    strength: str
    dosage_form: str
    criticality: str
    storage_requirement: str
    cold_chain_required: bool
    active_hospital_usable_stock: int
    active_hospital_days_of_supply: float | None
    predicted_stockout_date: date | None
    urgency_score: int
    total_hospital_deficit_units: int
    internal_redistribution_coverable_units: int
    unresolved_external_deficit_units: int
    external_coverable_units: int
    coverage_pct: float
    requires_split_fulfilment: bool
    internal_priority_note: str
    selected_donors: list[ExternalDonorProposal]
    rejected_donors: list[RejectedDonorExplanation]


class SmartMedicineExchangeResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    unresolved_shortages_count: int
    internally_resolvable_first_count: int
    external_matched_plans_count: int
    split_fulfilment_plans_count: int
    total_external_coverable_units: int
    plans: list[UnresolvedShortageExchangePlan]


class ExternalTransferRead(BaseModel):
    id: int
    transfer_code: str
    parent_request_group: str | None
    rematch_parent_id: int | None
    source_hospital_id: int
    source_hospital_code: str
    source_hospital_name: str
    destination_hospital_id: int
    destination_hospital_code: str
    destination_hospital_name: str
    source_department_code: str | None
    destination_department_code: str | None
    direction_for_active_hospital: str
    medicine_id: int
    medicine_name: str
    strength: str
    dosage_form: str
    ndc_code: str
    criticality: str
    batch_id: int | None
    batch_number: str | None
    recipient_batch_id: int | None
    quantity_requested: int
    quantity_approved: int
    quantity_reserved: int
    quantity_dispatched: int
    quantity_received: int
    status: str
    urgency: str
    distance_km: float
    estimated_transit_hours: float
    transport_cost_usd: float
    cold_chain_required: bool
    donor_expiry_date: date | None
    requested_by_email: str
    approved_by_email: str | None
    dispatched_by_email: str | None
    received_by_email: str | None
    requested_at: datetime
    updated_at: datetime
    reason: str
    rejection_reason: str | None
    status_history: list[StatusHistoryEvent]
    can_approve_or_dispatch: bool
    can_receive_or_complete: bool


class ExternalTransferCreateRequest(BaseModel):
    source_hospital_id: int
    medicine_id: int
    batch_id: int | None = None
    quantity_requested: int = Field(..., gt=0)
    urgency: str = Field(default="URGENT")
    reason: str = Field(..., min_length=5, max_length=320)
    rematch_parent_id: int | None = None


class ExternalSplitLeg(BaseModel):
    source_hospital_id: int
    batch_id: int | None = None
    quantity_requested: int = Field(..., gt=0)


class ExternalSplitTransferCreateRequest(BaseModel):
    medicine_id: int
    allocations: list[ExternalSplitLeg] = Field(..., min_length=1)
    urgency: str = Field(default="URGENT")
    reason: str = Field(..., min_length=5, max_length=320)
    rematch_parent_id: int | None = None


class ExternalApproveRequest(BaseModel):
    quantity_approved: int | None = Field(default=None, gt=0)
    note: str | None = Field(default=None, max_length=240)


class ExternalRejectRequest(BaseModel):
    rejection_reason: str = Field(..., min_length=3, max_length=240)


class ExternalDispatchRequest(BaseModel):
    note: str | None = Field(default=None, max_length=240)


class ExternalReceiveRequest(BaseModel):
    quantity_received: int | None = Field(default=None, gt=0)
    destination_department_id: int | None = None
    note: str | None = Field(default=None, max_length=240)


class ExternalCompleteRequest(BaseModel):
    note: str | None = Field(default=None, max_length=240)


class ExternalForecastImpact(BaseModel):
    source_hospital_code: str
    source_usable_stock: int
    source_days_of_supply: float | None
    source_stockout_within_horizon: bool
    destination_hospital_code: str
    destination_usable_stock: int
    destination_days_of_supply: float | None
    destination_urgency_score: int
    destination_stockout_within_horizon: bool


class ExternalTransferActionResponse(BaseModel):
    transfer: ExternalTransferRead
    forecast_impact: ExternalForecastImpact
    rematch_plan: UnresolvedShortageExchangePlan | None = None
