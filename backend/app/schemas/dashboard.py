from pydantic import BaseModel

from app.schemas.auth import HospitalBrief


class InventoryHealthBucket(BaseModel):
    status: str
    label: str
    batch_count: int
    units_on_hand: int
    value_usd: float


class DepartmentHealthSummary(BaseModel):
    department_id: int
    department_code: str
    department_name: str
    specialty: str
    bed_count: int
    is_critical_care: bool
    active_batches: int
    at_risk_batches: int
    units_on_hand: int
    units_consumed_30d: int
    health_score: int
    health_status: str
    shortage_risk_score: int = 40
    expiry_risk_score: int = 30
    stock_coverage_score: int = 30
    score_explanation: str = ""


class DataFreshnessSummary(BaseModel):
    last_inventory_update_at: str | None = None
    hours_since_update: float | None = None
    freshness_status: str  # "FRESH" | "AGING" | "STALE"
    incomplete_records_count: int = 0
    incomplete_records_warning: str | None = None
    avg_forecast_confidence_pct: float = 0.0


class PriorityActionItem(BaseModel):
    id: str
    severity: str
    category: str
    title: str
    subtitle: str
    metric_label: str
    target_route: str
    action_label: str
    priority_score: int = 0


class OverviewSummaryKPIs(BaseModel):
    total_inventory_units: int
    total_inventory_value_usd: float
    active_batches: int
    predicted_shortages: int
    critical_shortages: int
    expiry_risk_batches: int
    expiry_risk_value_usd: float
    expired_batches: int
    pending_requests: int
    pending_transfers: int
    open_purchase_orders: int


class DashboardOverviewResponse(BaseModel):
    hospital: HospitalBrief
    kpis: OverviewSummaryKPIs
    inventory_health: list[InventoryHealthBucket]
    department_health: list[DepartmentHealthSummary]
    top_priority_actions: list[PriorityActionItem]
    data_freshness: DataFreshnessSummary
