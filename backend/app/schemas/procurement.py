from datetime import date, datetime

from pydantic import BaseModel, Field


class SupplierScorecard(BaseModel):
    supplier_id: int
    supplier_code: str
    supplier_name: str
    city: str
    state: str
    contract_tier: str
    cold_chain_capable: bool
    contact_email: str
    distance_km: float
    avg_lead_time_days: float
    effective_lead_time_days: float
    min_lead_time_days: int
    max_lead_time_days: int
    total_orders_evaluated: int
    delivered_orders: int
    on_time_orders: int
    delayed_orders: int
    on_time_rate_pct: float
    fulfilment_rate_pct: float
    avg_delay_days: float
    reliability_score: int  # 0–100 deterministic score
    price_multiplier: float


class SupplierOfferComparison(BaseModel):
    supplier_id: int
    supplier_code: str
    supplier_name: str
    contract_tier: str
    cold_chain_capable: bool
    eligible: bool
    ineligible_reason: str | None = None
    distance_km: float
    effective_lead_time_days: float
    expected_delivery_date: date
    reliability_score: int
    fulfilment_rate_pct: float
    avg_delay_days: float
    estimated_unit_cost_usd: float
    estimated_total_cost_usd: float
    selection_score: float


class ProcurementRecommendationItem(BaseModel):
    medicine_id: int
    ndc_code: str
    medicine_name: str
    strength: str
    dosage_form: str
    therapeutic_class: str
    criticality: str
    cold_chain_required: bool
    unit_of_measure: str
    # Demand & stock inputs
    forecast_daily_avg: float
    horizon_days: int
    current_usable_stock: int
    expiring_within_horizon_units: int
    min_safety_stock: int
    emergency_reserve_units: int
    confirmed_incoming_po_units: int
    approved_incoming_transfer_units: int
    draft_po_units: int
    gross_requirement_units: int
    net_shortfall_before_redistribution: int
    # Decision hierarchy breakdown
    feasible_intra_hospital_units: int
    feasible_inter_hospital_units: int
    remaining_unmet_demand: int
    parallel_urgent_procurement: bool
    decision_path: str  # "INTRA_RESOLVED" | "INTER_RESOLVED" | "PROCURE_REMAINING" | "PARALLEL_URGENT" | "COVERED_BY_INCOMING"
    # Recommendation output
    recommended_order_qty: int
    recommended_order_date: date
    expected_delivery_date: date
    predicted_stockout_date: date | None
    days_of_supply: float | None
    urgency_level: str  # "CRITICAL" | "HIGH" | "MODERATE" | "LOW"
    shortage_risk_if_no_action: str
    quantity_explanation: str
    # Preferred supplier & cost
    preferred_supplier_id: int
    preferred_supplier_code: str
    preferred_supplier_name: str
    preferred_supplier_reliability: int
    preferred_supplier_lead_days: float
    estimated_unit_cost_usd: float
    estimated_purchase_cost_usd: float
    supplier_options: list[SupplierOfferComparison]
    has_existing_draft_po: bool
    has_confirmed_incoming_po: bool


class ProcurementSummaryMetrics(BaseModel):
    total_medicines_evaluated: int
    recommendations_count: int
    urgent_recommendations_count: int
    parallel_urgent_count: int
    covered_by_redistribution_count: int
    covered_by_incoming_count: int
    total_recommended_units: int
    estimated_total_budget_usd: float
    draft_pos_count: int
    confirmed_incoming_pos_count: int
    received_pos_count: int
    avg_supplier_reliability_score: float


class ProcurementPlanResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    scope_type: str  # "HOSPITAL" | "DEPARTMENT"
    scope_department_id: int | None = None
    scope_department_name: str | None = None
    horizon_days: int
    summary: ProcurementSummaryMetrics
    recommendations: list[ProcurementRecommendationItem]
    supplier_scorecards: list[SupplierScorecard]


class CreateDraftPurchaseOrderRequest(BaseModel):
    medicine_id: int
    supplier_id: int
    quantity_ordered: int = Field(..., gt=0)
    priority: str = Field(default="STANDARD")  # "EMERGENCY" | "EXPEDITED" | "STANDARD"
    department_id: int | None = None
    notes: str | None = Field(default=None, max_length=400)
    auto_approve: bool = False


class ReceivePurchaseOrderRequest(BaseModel):
    quantity_received: int | None = Field(default=None, gt=0)
    department_id: int | None = None
    batch_number: str | None = Field(default=None, max_length=48)
    notes: str | None = Field(default=None, max_length=400)


class PurchaseOrderActionResponse(BaseModel):
    id: int
    po_number: str
    hospital_id: int
    hospital_name: str
    supplier_id: int
    supplier_name: str
    medicine_id: int
    medicine_name: str
    criticality: str
    quantity_ordered: int
    unit_cost_usd: float
    total_cost_usd: float
    status: str
    priority: str
    ordered_at: datetime
    expected_delivery_date: date
    actual_delivery_date: date | None
    distance_km: float
    lead_time_days: int
    created_by_email: str
    notes: str | None
    created_batch_number: str | None = None
    created_batch_id: int | None = None
    message: str
