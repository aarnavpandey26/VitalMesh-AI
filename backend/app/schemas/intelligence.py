from datetime import date, datetime

from pydantic import BaseModel

from app.schemas.inventory import ConsumptionPoint


class BacktestSummary(BaseModel):
    test_days: int
    mae: float
    rmse: float
    mape_pct: float | None
    wape_pct: float | None
    bias: float


class StockoutForecastItem(BaseModel):
    medicine_id: int
    ndc_code: str
    medicine_name: str
    strength: str
    dosage_form: str
    therapeutic_class: str
    criticality: str
    unit_of_measure: str
    units_on_hand: int
    confirmed_incoming_units: int
    expiring_within_horizon_units: int
    projected_ending_stock: int
    ma_7: float
    ma_30: float
    ewma_daily: float
    forecast_daily_avg: float
    projected_horizon_demand: float
    trend_direction: str
    trend_slope_weekly_pct: float
    demand_std_30d: float
    coefficient_of_variation: float
    spike_detected: bool
    spike_magnitude_pct: float
    supplier_lead_time_days: float
    configured_safety_stock: int
    calculated_safety_stock: int
    reorder_point: int
    days_of_supply: float | None
    predicted_stockout_date: date | None
    stockout_within_horizon: bool
    urgency_score: int
    risk_level: str
    confidence_level: str
    confidence_score: int
    recommended_action: str
    recommended_order_qty: int
    risk_explanation: str = ""
    observed_days: int
    missing_days_30d: int
    zero_consumption: bool
    insufficient_history: bool
    backtest: BacktestSummary
    departments_holding: list[str]


class PortfolioBacktestMetrics(BaseModel):
    medicines_backtested: int
    holdout_days: int
    avg_mae: float
    avg_rmse: float
    avg_mape_pct: float | None
    avg_wape_pct: float | None
    avg_bias: float


class CriticalMedicineAlert(BaseModel):
    medicine_id: int
    medicine_name: str
    strength: str
    criticality: str
    urgency_score: int
    days_of_supply: float | None
    predicted_stockout_date: date | None
    supplier_lead_time_days: float
    confirmed_incoming_units: int
    expiring_within_horizon_units: int
    recommended_action: str


class StockoutForecastsResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    scope_type: str
    scope_department_id: int | None
    scope_department_name: str | None
    horizon_days: int
    total_medicines_evaluated: int
    critical_risk_count: int
    high_risk_count: int
    watch_risk_count: int
    stockouts_within_horizon: int
    total_confirmed_incoming_units: int
    total_expiring_in_horizon_units: int
    portfolio_backtest: PortfolioBacktestMetrics
    critical_alerts: list[CriticalMedicineAlert]
    items: list[StockoutForecastItem]


class ConsumptionForecastChartPoint(BaseModel):
    date: date
    actual_consumption: float | None = None
    backtest_predicted: float | None = None
    forecast_predicted: float | None = None


class InventoryDepletionChartPoint(BaseModel):
    date: date
    day_index: int
    predicted_demand: float
    incoming_units: float
    expiring_units: float
    projected_usable_stock: float
    cumulative_shortfall: float


class MedicineForecastDetailResponse(BaseModel):
    hospital_code: str
    scope_label: str
    horizon_days: int
    item: StockoutForecastItem
    consumption_chart: list[ConsumptionForecastChartPoint]
    depletion_chart: list[InventoryDepletionChartPoint]


class ExpiryRescueItem(BaseModel):
    batch_id: int
    batch_number: str
    medicine_id: int
    medicine_name: str
    ndc_code: str
    criticality: str
    storage_requirement: str
    department_code: str
    department_name: str
    quantity_on_hand: int
    value_at_risk_usd: float
    expiry_date: date
    days_until_expiry: int
    status: str
    local_expected_consumption_before_expiry: int
    surplus_at_risk_units: int
    recommended_action: str
    suggested_target_hospital_code: str | None
    suggested_target_hospital_name: str | None
    suggested_target_distance_km: float | None


class ExpiryRescueResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    batches_at_risk: int
    expired_batches: int
    expiring_30d_batches: int
    total_value_at_risk_usd: float
    items: list[ExpiryRescueItem]


class InternalTransferOpportunity(BaseModel):
    id: str
    medicine_id: int
    medicine_name: str
    ndc_code: str
    criticality: str
    from_department_code: str
    from_department_name: str
    from_batch_number: str
    from_quantity_on_hand: int
    from_days_until_expiry: int
    to_department_code: str
    to_department_name: str
    to_quantity_on_hand: int
    to_reorder_threshold: int
    recommended_units: int
    priority: str
    reason: str


class InternalTransfersResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    opportunities_count: int
    total_rebalanceable_units: int
    items: list[InternalTransferOpportunity]


class NetworkHospitalNode(BaseModel):
    id: int
    code: str
    name: str
    tier: str
    city: str
    state: str
    region: str
    bed_capacity: int
    is_cold_chain_hub: bool
    is_active_hospital: bool
    department_count: int
    active_batches: int
    total_units_on_hand: int
    inventory_value_usd: float
    low_or_critical_batches: int
    expiring_30d_batches: int
    distance_from_active_km: float
    estimated_transit_hours: float
    health_score: int


class HospitalNetworkResponse(BaseModel):
    active_hospital_code: str
    total_hospitals: int
    total_network_beds: int
    cold_chain_hubs: int
    nodes: list[NetworkHospitalNode]


class MedicineExchangeMatch(BaseModel):
    id: str
    direction: str
    medicine_id: int
    medicine_name: str
    criticality: str
    storage_requirement: str
    peer_hospital_id: int
    peer_hospital_code: str
    peer_hospital_name: str
    peer_city: str
    distance_km: float
    estimated_transit_hours: float
    active_hospital_units: int
    active_hospital_dos: float | None
    peer_hospital_units: int
    peer_hospital_dos: float | None
    suggested_exchange_units: int
    estimated_value_usd: float
    rationale: str


class MedicineExchangeResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    inbound_opportunities: int
    outbound_opportunities: int
    matches: list[MedicineExchangeMatch]


class CriticalityExposureItem(BaseModel):
    criticality: str
    inventory_value_usd: float
    at_risk_value_usd: float
    low_or_critical_batches: int
    expiring_batches: int


class SupplierPerformanceItem(BaseModel):
    supplier_code: str
    supplier_name: str
    avg_lead_time_days: float
    on_time_reliability_pct: float
    distance_km: float
    active_batches: int


class DepartmentPerformanceItem(BaseModel):
    department_id: int
    department_code: str
    department_name: str
    units_dispensed_30d: int
    stockout_events_30d: int
    active_batches: int
    expiring_batches: int
    completed_transfers: int
    health_score: int


class ImpactAnalyticsResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    # Existing core KPIs
    units_dispensed_90d: int
    stockout_events_90d: int
    fulfillment_rate_pct: float
    value_protected_by_transfers_usd: float
    expiry_value_at_risk_usd: float
    avg_supplier_lead_time_days: float
    # Phase 10 Measured metrics (persisted DB transactions, deduplicated)
    completed_internal_transfers: int = 0
    completed_external_transfers: int = 0
    units_redistributed_internal: int = 0
    units_redistributed_external: int = 0
    total_units_redistributed: int = 0
    internal_fulfilment_share_pct: float = 0.0
    external_fulfilment_share_pct: float = 0.0
    avg_internal_transfer_hours: float | None = None
    avg_external_transfer_hours: float | None = None
    # Phase 10 Estimated metrics (deterministic model outputs, clearly tagged)
    units_rescued_from_expiry: int = 0
    estimated_shortages_prevented: int = 0
    estimated_procurement_cost_avoided_usd: float = 0.0
    # Breakdowns
    department_performance: list[DepartmentPerformanceItem] = []
    consumption_trend_90d: list[ConsumptionPoint]
    criticality_exposure: list[CriticalityExposureItem]
    supplier_performance: list[SupplierPerformanceItem]


class GlobalSearchResult(BaseModel):
    id: str
    type: str
    title: str
    subtitle: str
    badge: str | None = None
    target_route: str


class GlobalSearchResponse(BaseModel):
    query: str
    total: int
    results: list[GlobalSearchResult]


class NotificationItem(BaseModel):
    id: str
    severity: str
    category: str
    title: str
    message: str
    timestamp: datetime
    target_route: str


class NotificationsResponse(BaseModel):
    hospital_code: str
    unread_count: int
    items: list[NotificationItem]
