export interface HospitalBrief {
  id: number;
  code: string;
  name: string;
  tier: string;
  city: string;
  state: string;
  region: string;
  bed_capacity: number;
  is_cold_chain_hub: boolean;
}

export interface DepartmentBrief {
  id: number;
  code: string;
  name: string;
}

export interface DemoAccount {
  id: number;
  email: string;
  full_name: string;
  title: string;
  role: "NETWORK_ADMIN" | "HOSPITAL_ADMIN" | "PHARMACY_DIRECTOR" | "CLINICAL_VIEWER" | string;
  hospital: HospitalBrief | null;
  assigned_hospitals?: HospitalBrief[];
  assigned_department?: DepartmentBrief | null;
  permissions: string[];
}

export interface SessionResponse {
  access_token: string;
  token_type: string;
  expires_at: string;
  user: DemoAccount;
  active_hospital: HospitalBrief;
  assigned_hospitals: HospitalBrief[];
  assigned_department?: DepartmentBrief | null;
  can_switch_hospitals: boolean;
  is_demo_session?: boolean;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  database: {
    hospitals: number;
    departments: number;
    medicines: number;
    daily_consumption_records: number;
  };
}

export interface InventoryHealthBucket {
  status: string;
  label: string;
  batch_count: number;
  units_on_hand: number;
  value_usd: number;
}

export interface DepartmentHealthSummary {
  department_id: number;
  department_code: string;
  department_name: string;
  specialty: string;
  bed_count: number;
  is_critical_care: boolean;
  active_batches: number;
  at_risk_batches: number;
  units_on_hand: number;
  units_consumed_30d: number;
  health_score: number;
  health_status: "OPTIMAL" | "WATCH" | "AT_RISK" | string;
  shortage_risk_score?: number;
  expiry_risk_score?: number;
  stock_coverage_score?: number;
  score_explanation?: string;
}

export interface DataFreshnessSummary {
  last_inventory_update_at: string | null;
  hours_since_update: number | null;
  freshness_status: "FRESH" | "AGING" | "STALE" | string;
  incomplete_records_count: number;
  incomplete_records_warning: string | null;
  avg_forecast_confidence_pct: number;
}

export interface PriorityActionItem {
  id: string;
  severity: "CRITICAL" | "HIGH" | "MEDIUM" | string;
  category: string;
  title: string;
  subtitle: string;
  metric_label: string;
  target_route: string;
  action_label: string;
  priority_score?: number;
}

export interface OverviewSummaryKPIs {
  total_inventory_units: number;
  total_inventory_value_usd: number;
  active_batches: number;
  predicted_shortages: number;
  critical_shortages: number;
  expiry_risk_batches: number;
  expiry_risk_value_usd: number;
  expired_batches: number;
  pending_requests: number;
  pending_transfers: number;
  open_purchase_orders: number;
}

export interface DashboardOverview {
  hospital: HospitalBrief;
  kpis: OverviewSummaryKPIs;
  inventory_health: InventoryHealthBucket[];
  department_health: DepartmentHealthSummary[];
  top_priority_actions: PriorityActionItem[];
  data_freshness?: DataFreshnessSummary;
}

export interface DepartmentSummary {
  id: number;
  hospital_id: number;
  code: string;
  name: string;
  specialty: string;
  bed_count: number;
  demand_multiplier: number;
  is_critical_care: boolean;
  active_batch_count: number;
  total_units_on_hand: number;
  total_safety_stock: number;
  low_or_critical_batches: number;
  units_consumed_30d: number;
}

export interface DepartmentMedicineRow {
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  category: string;
  strength: string;
  dosage_form: string;
  unit_of_measure: string;
  criticality: string;
  total_quantity: number;
  unexpired_quantity: number;
  expired_quantity: number;
  min_safety_stock: number;
  par_level: number;
  avg_daily_consumption: number;
  predicted_days_remaining: number | null;
  earliest_expiry_date: string | null;
  status: "SURPLUS" | "HEALTHY" | "AT_RISK" | "SHORTAGE" | string;
  batches: FefoBatchSummary[];
}

export interface DepartmentDetailResponse {
  department: DepartmentSummary;
  hospital_code: string;
  hospital_name: string;
  medicines: DepartmentMedicineRow[];
  consumption_trend_90d: ConsumptionPoint[];
}

export interface DepartmentBrief {
  id: number;
  code: string;
  name: string;
  specialty: string;
  is_critical_care: boolean;
}

export interface AvailabilityMatrixRow {
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  category: string;
  strength: string;
  dosage_form: string;
  criticality: string;
  department_quantities: Record<string, number>;
  department_safety_stocks: Record<string, number>;
  hospital_total_quantity: number;
  hospital_unexpired_quantity: number;
  hospital_min_safety_stock: number;
  avg_daily_consumption: number;
  predicted_days_remaining: number | null;
  status: "SURPLUS" | "HEALTHY" | "AT_RISK" | "SHORTAGE" | string;
}

export interface DepartmentAvailabilityMatrixResponse {
  hospital_code: string;
  hospital_name: string;
  departments: DepartmentBrief[];
  rows: AvailabilityMatrixRow[];
}

export interface HospitalRead extends HospitalBrief {
  latitude: number;
  longitude: number;
  department_count: number;
  distance_from_active_km: number | null;
  estimated_transit_hours: number | null;
}

export interface HospitalDetail extends HospitalRead {
  departments: DepartmentSummary[];
}

export interface MedicineCatalogItem {
  id: number;
  ndc_code: string;
  name: string;
  generic_name: string;
  strength: string;
  therapeutic_class: string;
  dosage_form: string;
  unit_of_measure: string;
  criticality: string;
  storage_requirement: string;
  unit_cost_usd: number;
  default_reorder_days: number;
  shelf_life_days: number;
  hospital_units_on_hand: number;
  hospital_batch_count: number;
  hospital_avg_daily_use_30d: number;
  estimated_days_of_supply: number | null;
}

export interface SupplierRead {
  id: number;
  code: string;
  name: string;
  city: string;
  state: string;
  latitude: number;
  longitude: number;
  avg_lead_time_days: number;
  min_lead_time_days: number;
  max_lead_time_days: number;
  on_time_reliability: number;
  cold_chain_capable: boolean;
  contact_email: string;
  contract_tier: string;
  distance_to_hospital_km: number;
  estimated_transit_hours: number;
  active_batches_supplied: number;
}

export interface InventoryBatch {
  id: number;
  batch_number: string;
  hospital_id: number;
  hospital_code: string;
  department_id: number;
  department_code: string;
  department_name: string;
  medicine_id: number;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  ndc_code: string;
  therapeutic_class: string;
  criticality: string;
  storage_requirement: string;
  supplier_id: number;
  supplier_name: string;
  quantity_on_hand: number;
  initial_quantity: number;
  reorder_threshold: number;
  par_level: number;
  unit_cost_usd: number;
  total_value_usd: number;
  manufactured_date: string;
  expiry_date: string;
  days_until_expiry: number;
  received_at: string;
  status: string;
}

export interface FefoBatchSummary {
  id: number;
  batch_number: string;
  department_id: number;
  department_code: string;
  department_name: string;
  supplier_id: number;
  supplier_name: string;
  quantity_on_hand: number;
  unit_cost_usd: number;
  manufactured_date: string;
  expiry_date: string;
  days_until_expiry: number;
  is_expired: boolean;
  status: string;
}

export interface DepartmentStockSlice {
  department_id: number;
  department_code: string;
  department_name: string;
  total_quantity: number;
  unexpired_quantity: number;
  expired_quantity: number;
  min_safety_stock: number;
  par_level: number;
  avg_daily_consumption: number;
  predicted_days_remaining: number | null;
  batch_count: number;
  earliest_expiry_date: string | null;
  status: "SURPLUS" | "HEALTHY" | "AT_RISK" | "SHORTAGE" | string;
}

export interface HospitalMedicineInventoryItem {
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  generic_name: string;
  category: string;
  strength: string;
  dosage_form: string;
  unit_of_measure: string;
  criticality: string;
  storage_requirement: string;
  unit_cost_usd: number;
  total_quantity: number;
  available_unexpired_quantity: number;
  expired_quantity: number;
  total_value_usd: number;
  min_safety_stock: number;
  avg_daily_consumption: number;
  predicted_days_remaining: number | null;
  earliest_expiry_date: string | null;
  earliest_days_until_expiry: number | null;
  status: "SURPLUS" | "HEALTHY" | "AT_RISK" | "SHORTAGE" | string;
  batch_numbers: string[];
  batches: FefoBatchSummary[];
  departments: DepartmentStockSlice[];
}

export interface HospitalInventorySummaryResponse {
  hospital_code: string;
  hospital_name: string;
  total_medicines: number;
  total_batches: number;
  total_units: number;
  total_value_usd: number;
  status_counts: Record<string, number>;
  categories: string[];
  items: HospitalMedicineInventoryItem[];
}

export interface InventoryBatchCreatePayload {
  department_id: number;
  medicine_id: number;
  supplier_id: number;
  batch_number: string;
  quantity_on_hand: number;
  unit_cost_usd: number;
  manufactured_date: string;
  expiry_date: string;
  min_safety_stock?: number | null;
}

export interface InventoryBatchUpdatePayload {
  department_id?: number;
  supplier_id?: number;
  batch_number?: string;
  quantity_on_hand?: number;
  unit_cost_usd?: number;
  manufactured_date?: string;
  expiry_date?: string;
  min_safety_stock?: number | null;
}

export interface FefoDispensePayload {
  department_id: number;
  medicine_id: number;
  units: number;
  notes?: string;
}

export interface FefoDeductionLine {
  batch_id: number;
  batch_number: string;
  expiry_date: string;
  units_deducted: number;
  remaining_quantity: number;
}

export interface FefoDispenseResponse {
  department_id: number;
  department_code: string;
  medicine_id: number;
  medicine_name: string;
  units_dispensed: number;
  remaining_department_unexpired_stock: number;
  deductions: FefoDeductionLine[];
}

export interface CsvImportRowError {
  row_number: number;
  batch_number: string | null;
  error: string;
}

export interface CsvImportResponse {
  created_count: number;
  skipped_count: number;
  errors: CsvImportRowError[];
}

export interface ConsumptionPoint {
  record_date: string;
  total_units_consumed: number;
  stockout_events: number;
}

export interface PurchaseOrder {
  id: number;
  po_number: string;
  hospital_id: number;
  hospital_name: string;
  supplier_id: number;
  supplier_name: string;
  medicine_id: number;
  medicine_name: string;
  criticality: string;
  quantity_ordered: number;
  unit_cost_usd: number;
  total_cost_usd: number;
  status: string;
  priority: string;
  ordered_at: string;
  expected_delivery_date: string;
  actual_delivery_date: string | null;
  distance_km: number;
  lead_time_days: number;
  created_by_email: string;
  notes: string | null;
}

export interface TransferRequest {
  id: number;
  transfer_code: string;
  parent_request_group: string | null;
  rematch_parent_id: number | null;
  source_hospital_id: number;
  source_hospital_code: string;
  source_hospital_name: string;
  destination_hospital_id: number;
  destination_hospital_code: string;
  destination_hospital_name: string;
  source_department_code: string | null;
  destination_department_code: string | null;
  direction_for_active_hospital: "INBOUND" | "OUTBOUND" | string;
  medicine_id: number;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  ndc_code: string;
  criticality: string;
  batch_id: number | null;
  batch_number: string | null;
  recipient_batch_id: number | null;
  quantity_requested: number;
  quantity_approved: number;
  quantity_reserved: number;
  quantity_dispatched: number;
  quantity_received: number;
  status: string;
  urgency: string;
  distance_km: number;
  estimated_transit_hours: number;
  transport_cost_usd: number;
  cold_chain_required: boolean;
  donor_expiry_date: string | null;
  requested_by_email: string;
  approved_by_email: string | null;
  dispatched_by_email: string | null;
  received_by_email: string | null;
  requested_at: string;
  updated_at: string;
  reason: string;
  rejection_reason: string | null;
  status_history: StatusHistoryEvent[];
  can_approve_or_dispatch: boolean;
  can_receive_or_complete: boolean;
}

export interface ExternalForecastImpact {
  source_hospital_code: string;
  source_usable_stock: number;
  source_days_of_supply: number | null;
  source_stockout_within_horizon: boolean;
  destination_hospital_code: string;
  destination_usable_stock: number;
  destination_days_of_supply: number | null;
  destination_urgency_score: number;
  destination_stockout_within_horizon: boolean;
}

export interface ExternalTransferActionResponse {
  transfer: TransferRequest;
  forecast_impact: ExternalForecastImpact;
  rematch_plan: UnresolvedShortageExchangePlan | null;
}

export interface AuditLog {
  id: number;
  hospital_id: number | null;
  hospital_code: string | null;
  actor_email: string;
  actor_role: string;
  action: string;
  resource_type: string;
  resource_id: string;
  status: string;
  details: string;
  created_at: string;
}

export interface BacktestSummary {
  test_days: number;
  mae: number;
  rmse: number;
  mape_pct: number | null;
  wape_pct: number | null;
  bias: number;
}

export interface StockoutForecastItem {
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  therapeutic_class: string;
  criticality: string;
  unit_of_measure: string;
  units_on_hand: number;
  confirmed_incoming_units: number;
  expiring_within_horizon_units: number;
  projected_ending_stock: number;
  ma_7: number;
  ma_30: number;
  ewma_daily: number;
  forecast_daily_avg: number;
  projected_horizon_demand: number;
  trend_direction: "RISING" | "FALLING" | "STABLE" | "SPIKE" | string;
  trend_slope_weekly_pct: number;
  demand_std_30d: number;
  coefficient_of_variation: number;
  spike_detected: boolean;
  spike_magnitude_pct: number;
  supplier_lead_time_days: number;
  configured_safety_stock: number;
  calculated_safety_stock: number;
  reorder_point: number;
  days_of_supply: number | null;
  predicted_stockout_date: string | null;
  stockout_within_horizon: boolean;
  urgency_score: number;
  risk_level: "CRITICAL" | "HIGH" | "WATCH" | "STABLE" | string;
  confidence_level: "HIGH" | "MEDIUM" | "LOW" | string;
  confidence_score: number;
  recommended_action: string;
  recommended_order_qty: number;
  risk_explanation?: string;
  observed_days: number;
  missing_days_30d: number;
  zero_consumption: boolean;
  insufficient_history: boolean;
  backtest: BacktestSummary;
  departments_holding: string[];
}

export interface PortfolioBacktestMetrics {
  medicines_backtested: number;
  holdout_days: number;
  avg_mae: number;
  avg_rmse: number;
  avg_mape_pct: number | null;
  avg_wape_pct: number | null;
  avg_bias: number;
}

export interface CriticalMedicineAlert {
  medicine_id: number;
  medicine_name: string;
  strength: string;
  criticality: string;
  urgency_score: number;
  days_of_supply: number | null;
  predicted_stockout_date: string | null;
  supplier_lead_time_days: number;
  confirmed_incoming_units: number;
  expiring_within_horizon_units: number;
  recommended_action: string;
}

export interface StockoutForecastsResponse {
  hospital_code: string;
  hospital_name: string;
  scope_type: "HOSPITAL" | "DEPARTMENT" | string;
  scope_department_id: number | null;
  scope_department_name: string | null;
  horizon_days: number;
  total_medicines_evaluated: number;
  critical_risk_count: number;
  high_risk_count: number;
  watch_risk_count: number;
  stockouts_within_horizon: number;
  total_confirmed_incoming_units: number;
  total_expiring_in_horizon_units: number;
  portfolio_backtest: PortfolioBacktestMetrics;
  critical_alerts: CriticalMedicineAlert[];
  items: StockoutForecastItem[];
}

export interface ConsumptionForecastChartPoint {
  date: string;
  actual_consumption: number | null;
  backtest_predicted: number | null;
  forecast_predicted: number | null;
}

export interface InventoryDepletionChartPoint {
  date: string;
  day_index: number;
  predicted_demand: number;
  incoming_units: number;
  expiring_units: number;
  projected_usable_stock: number;
  cumulative_shortfall: number;
}

export interface MedicineForecastDetailResponse {
  hospital_code: string;
  scope_label: string;
  horizon_days: number;
  item: StockoutForecastItem;
  consumption_chart: ConsumptionForecastChartPoint[];
  depletion_chart: InventoryDepletionChartPoint[];
}

export interface RescueRecipientRecommendation {
  recipient_type: "INTERNAL_DEPARTMENT" | "EXTERNAL_HOSPITAL" | string;
  target_hospital_id: number;
  target_hospital_code: string;
  target_hospital_name: string;
  target_department_id: number | null;
  target_department_code: string | null;
  target_department_name: string | null;
  recommended_transfer_qty: number;
  recipient_daily_consumption: number;
  recipient_existing_earlier_stock: number;
  recipient_absorption_capacity: number;
  transit_time_label: string;
  estimated_transit_hours: number;
  transport_cost_usd: number;
  cold_chain_compatible: boolean;
  selection_reason: string;
}

export interface ExpiryRescueItem {
  batch_id: number;
  batch_number: string;
  medicine_id: number;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  ndc_code: string;
  criticality: string;
  storage_requirement: string;
  cold_chain_required: boolean;
  department_id: number;
  department_code: string;
  department_name: string;
  remaining_quantity: number;
  reserved_quantity: number;
  unreserved_quantity: number;
  unit_cost_usd: number;
  expiry_date: string;
  days_until_expiry: number;
  wastage_type: "ACTUAL_WASTAGE" | "PREDICTED_WASTAGE" | "LOW_RISK" | string;
  earlier_competing_batches_count: number;
  earlier_competing_units: number;
  forecast_consumption_before_expiry: number;
  predicted_unused_at_expiry: number;
  actual_expired_units: number;
  predicted_wastage_value_usd: number;
  actual_wastage_value_usd: number;
  donor_safety_stock_cap: number;
  recoverable_units: number;
  rescue_feasible: boolean;
  rescue_score: number;
  score_breakdown: Record<string, number>;
  risk_tier: "CRITICAL" | "HIGH" | "MODERATE" | "LOW" | string;
  status: string;
  recommended_action: string;
  recommended_recipient: RescueRecipientRecommendation | null;
}

export interface ExpiryTimelineBucket {
  bucket_key: string;
  label: string;
  batch_count: number;
  predicted_unused_units: number;
  actual_expired_units: number;
  recoverable_units: number;
  value_at_risk_usd: number;
}

export interface DepartmentExpiryBreakdown {
  department_id: number;
  department_code: string;
  department_name: string;
  batches_flagged: number;
  predicted_unused_units: number;
  actual_expired_units: number;
  recoverable_units: number;
  predicted_value_at_risk_usd: number;
  actual_wastage_value_usd: number;
}

export interface ExpiryRescueResponse {
  hospital_code: string;
  hospital_name: string;
  window_days: number;
  batches_at_risk: number;
  expired_batches: number;
  expiring_30d_batches: number;
  total_predicted_units_at_risk: number;
  total_actual_expired_units: number;
  total_predicted_value_at_risk_usd: number;
  total_actual_wastage_value_usd: number;
  total_value_at_risk_usd: number;
  total_recoverable_units: number;
  internal_recoverable_units: number;
  external_recoverable_units: number;
  risk_counts: Record<string, number>;
  expiry_timeline: ExpiryTimelineBucket[];
  department_breakdown: DepartmentExpiryBreakdown[];
  items: ExpiryRescueItem[];
}

export interface OutboundExpiryRescueProposalRequest {
  destination_hospital_id: number;
  medicine_id: number;
  batch_id: number;
  quantity_requested: number;
  reason: string;
}

export interface StatusHistoryEvent {
  status: string;
  actor_email: string;
  actor_role: string;
  note: string;
  timestamp: string;
}

export interface DonorProtectionBreakdown {
  donor_usable_stock: number;
  forecast_donor_demand_protected: number;
  min_safety_stock_protected: number;
  emergency_reserve_protected: number;
  existing_reservations_protected: number;
  total_protected_floor: number;
  transferable_surplus: number;
}

export interface DonorMatchOption {
  source_department_id: number;
  source_department_code: string;
  source_department_name: string;
  batch_id: number;
  batch_number: string;
  expiry_date: string;
  days_until_expiry: number;
  batch_available_unreserved: number;
  recipient_safe_consumable_cap: number | null;
  recommended_allocation_units: number;
  expiry_rescue_flag: boolean;
  transfer_time_minutes: number;
  match_score: number;
  score_breakdown: Record<string, number>;
  donor_protection: DonorProtectionBreakdown;
}

export interface RedistributionRecommendation {
  id: string;
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  criticality: string;
  destination_department_id: number;
  destination_department_code: string;
  destination_department_name: string;
  recipient_usable_stock: number;
  recipient_forecast_daily: number;
  recipient_days_of_supply: number | null;
  recipient_predicted_stockout_date: string | null;
  recipient_urgency_score: number;
  recipient_deficit_units: number;
  total_coverable_internally: number;
  coverage_pct: number;
  requires_split_fulfilment: boolean;
  external_fallback_needed_units: number;
  donors: DonorMatchOption[];
  reason: string;
}

export interface InternalTransferRecord {
  id: number;
  transfer_code: string;
  parent_request_group: string | null;
  hospital_id: number;
  medicine_id: number;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  ndc_code: string;
  criticality: string;
  source_department_id: number;
  source_department_code: string;
  source_department_name: string;
  destination_department_id: number;
  destination_department_code: string;
  destination_department_name: string;
  batch_id: number;
  batch_number: string;
  recipient_batch_id: number | null;
  quantity_requested: number;
  quantity_approved: number;
  quantity_reserved: number;
  quantity_dispatched: number;
  quantity_received: number;
  status:
    | "REQUESTED"
    | "APPROVED"
    | "REJECTED"
    | "DISPATCHED"
    | "RECEIVED"
    | "COMPLETED"
    | string;
  urgency_score: number;
  match_score: number;
  transfer_time_minutes: number;
  expiry_rescue_flag: boolean;
  donor_expiry_date: string;
  requested_by_email: string;
  approved_by_email: string | null;
  dispatched_by_email: string | null;
  received_by_email: string | null;
  reason: string;
  rejection_reason: string | null;
  status_history: StatusHistoryEvent[];
  requested_at: string;
  updated_at: string;
}

export interface InternalTransfersDashboardResponse {
  hospital_code: string;
  hospital_name: string;
  recommended_plans_count: number;
  total_rebalanceable_units: number;
  split_plans_count: number;
  active_requests_count: number;
  total_reserved_units: number;
  completed_transfers_count: number;
  recommendations: RedistributionRecommendation[];
  transfers: InternalTransferRecord[];
}

export interface ForecastImpactSnapshot {
  donor_department_code: string;
  donor_usable_stock: number;
  donor_days_of_supply: number | null;
  donor_urgency_score: number;
  donor_stockout_within_horizon: boolean;
  recipient_department_code: string;
  recipient_usable_stock: number;
  recipient_days_of_supply: number | null;
  recipient_urgency_score: number;
  recipient_stockout_within_horizon: boolean;
}

export interface InternalTransferActionResponse {
  transfer: InternalTransferRecord;
  forecast_impact: ForecastImpactSnapshot;
}

export interface ShareableMedicineSurplus {
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  category: string;
  criticality: string;
  storage_requirement: string;
  cold_chain_required: boolean;
  shareable_surplus_units: number;
  earliest_expiry_date: string | null;
}

export interface NetworkHospitalNode {
  id: number;
  code: string;
  name: string;
  tier: string;
  city: string;
  state: string;
  region: string;
  latitude: number;
  longitude: number;
  bed_capacity: number;
  is_cold_chain_hub: boolean;
  is_active_hospital: boolean;
  distance_from_active_km: number;
  estimated_transit_hours: number;
  ambient_transport_cost_usd: number;
  cold_chain_transport_cost_usd: number;
  reliability_score_pct: number;
  completed_transfers_count: number;
  inventory_last_updated_at: string | null;
  freshness_label: string;
  shareable_medicines_count: number;
  total_shareable_surplus_units: number;
  shareable_medicines: ShareableMedicineSurplus[];
  demo_account_id: number | null;
  demo_account_name: string | null;
  demo_account_role: string | null;
}

export interface HospitalNetworkResponse {
  active_hospital_code: string;
  active_hospital_name: string;
  total_hospitals: number;
  total_network_beds: number;
  cold_chain_hubs: number;
  total_network_shareable_units: number;
  nodes: NetworkHospitalNode[];
}

export interface ExternalDonorProposal {
  source_hospital_id: number;
  source_hospital_code: string;
  source_hospital_name: string;
  source_city: string;
  source_department_id: number;
  source_department_code: string;
  batch_id: number;
  batch_number: string;
  donor_expiry_date: string;
  days_until_expiry: number;
  transferable_surplus_units: number;
  allocated_units: number;
  distance_km: number;
  estimated_transit_hours: number;
  transport_cost_usd: number;
  cold_chain_required: boolean;
  cold_chain_compatible: boolean;
  expiry_rescue_flag: boolean;
  hospital_reliability_pct: number;
  match_score: number;
  score_breakdown: Record<string, number>;
  selection_reason: string;
}

export interface RejectedDonorExplanation {
  hospital_id: number;
  hospital_code: string;
  hospital_name: string;
  city: string;
  distance_km: number;
  reason_code: string;
  explanation: string;
}

export interface UnresolvedShortageExchangePlan {
  id: string;
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  criticality: string;
  storage_requirement: string;
  cold_chain_required: boolean;
  active_hospital_usable_stock: number;
  active_hospital_days_of_supply: number | null;
  predicted_stockout_date: string | null;
  urgency_score: number;
  total_hospital_deficit_units: number;
  internal_redistribution_coverable_units: number;
  unresolved_external_deficit_units: number;
  external_coverable_units: number;
  coverage_pct: number;
  requires_split_fulfilment: boolean;
  internal_priority_note: string;
  selected_donors: ExternalDonorProposal[];
  rejected_donors: RejectedDonorExplanation[];
}

export interface MedicineExchangeResponse {
  hospital_code: string;
  hospital_name: string;
  unresolved_shortages_count: number;
  internally_resolvable_first_count: number;
  external_matched_plans_count: number;
  split_fulfilment_plans_count: number;
  total_external_coverable_units: number;
  plans: UnresolvedShortageExchangePlan[];
}

export interface CriticalityExposureItem {
  criticality: string;
  inventory_value_usd: number;
  at_risk_value_usd: number;
  low_or_critical_batches: number;
  expiring_batches: number;
}

export interface SupplierPerformanceItem {
  supplier_code: string;
  supplier_name: string;
  avg_lead_time_days: number;
  on_time_reliability_pct: number;
  distance_km: number;
  active_batches: number;
}

export interface DepartmentPerformanceItem {
  department_id: number;
  department_code: string;
  department_name: string;
  units_dispensed_30d: number;
  stockout_events_30d: number;
  active_batches: number;
  expiring_batches: number;
  completed_transfers: number;
  health_score: number;
}

export interface ImpactAnalyticsResponse {
  hospital_code: string;
  hospital_name: string;
  units_dispensed_90d: number;
  stockout_events_90d: number;
  fulfillment_rate_pct: number;
  value_protected_by_transfers_usd: number;
  expiry_value_at_risk_usd: number;
  avg_supplier_lead_time_days: number;
  completed_internal_transfers: number;
  completed_external_transfers: number;
  units_redistributed_internal: number;
  units_redistributed_external: number;
  total_units_redistributed: number;
  internal_fulfilment_share_pct: number;
  external_fulfilment_share_pct: number;
  avg_internal_transfer_hours: number | null;
  avg_external_transfer_hours: number | null;
  units_rescued_from_expiry: number;
  estimated_shortages_prevented: number;
  estimated_procurement_cost_avoided_usd: number;
  department_performance: DepartmentPerformanceItem[];
  consumption_trend_90d: ConsumptionPoint[];
  criticality_exposure: CriticalityExposureItem[];
  supplier_performance: SupplierPerformanceItem[];
}

export interface WhatIfSimulationRequest {
  demand_increase_pct: number;
  supplier_delay_days: number;
  unavailable_donor_hospital_ids: number[];
  simulate_transfer_rejection: boolean;
  horizon_days: number;
}

export interface SimulatedMedicineImpact {
  medicine_id: number;
  medicine_name: string;
  strength: string;
  criticality: string;
  baseline_days_of_supply: number | null;
  simulated_days_of_supply: number | null;
  baseline_risk_level: string;
  simulated_risk_level: string;
  baseline_shortfall_units: number;
  simulated_shortfall_units: number;
  recoverable_via_intervention_units: number;
  residual_unmet_units: number;
  estimated_emergency_procurement_usd: number;
}

export interface SimulationOutcomeSnapshot {
  stockouts_predicted: number;
  critical_alerts: number;
  high_risk_alerts: number;
  total_shortfall_units: number;
  estimated_procurement_cost_usd: number;
}

export interface WhatIfSimulationResponse {
  hospital_code: string;
  hospital_name: string;
  outcome_classification: string;
  live_inventory_modified: boolean;
  scenario_summary: string;
  demand_increase_pct: number;
  supplier_delay_days: number;
  unavailable_donor_hospital_codes: string[];
  simulate_transfer_rejection: boolean;
  horizon_days: number;
  baseline: SimulationOutcomeSnapshot;
  simulated_no_intervention: SimulationOutcomeSnapshot;
  simulated_with_intervention: SimulationOutcomeSnapshot;
  shortages_prevented_by_intervention: number;
  units_covered_by_intervention: number;
  most_impacted_medicines: SimulatedMedicineImpact[];
}

export interface GlobalSearchResult {
  id: string;
  type: string;
  title: string;
  subtitle: string;
  badge: string | null;
  target_route: string;
}

export interface GlobalSearchResponse {
  query: string;
  total: number;
  results: GlobalSearchResult[];
}

export interface NotificationItem {
  id: string;
  severity: "CRITICAL" | "WARNING" | "INFO" | string;
  category: string;
  title: string;
  message: string;
  timestamp: string;
  target_route: string;
}

export interface NotificationsResponse {
  hospital_code: string;
  unread_count: number;
  items: NotificationItem[];
}

export interface SupplierScorecard {
  supplier_id: number;
  supplier_code: string;
  supplier_name: string;
  city: string;
  state: string;
  contract_tier: string;
  cold_chain_capable: boolean;
  contact_email: string;
  distance_km: number;
  avg_lead_time_days: number;
  effective_lead_time_days: number;
  min_lead_time_days: number;
  max_lead_time_days: number;
  total_orders_evaluated: number;
  delivered_orders: number;
  on_time_orders: number;
  delayed_orders: number;
  on_time_rate_pct: number;
  fulfilment_rate_pct: number;
  avg_delay_days: number;
  reliability_score: number;
  price_multiplier: number;
}

export interface SupplierOfferComparison {
  supplier_id: number;
  supplier_code: string;
  supplier_name: string;
  contract_tier: string;
  cold_chain_capable: boolean;
  eligible: boolean;
  ineligible_reason: string | null;
  distance_km: number;
  effective_lead_time_days: number;
  expected_delivery_date: string;
  reliability_score: number;
  fulfilment_rate_pct: number;
  avg_delay_days: number;
  estimated_unit_cost_usd: number;
  estimated_total_cost_usd: number;
  selection_score: number;
}

export interface ProcurementRecommendationItem {
  medicine_id: number;
  ndc_code: string;
  medicine_name: string;
  strength: string;
  dosage_form: string;
  therapeutic_class: string;
  criticality: string;
  cold_chain_required: boolean;
  unit_of_measure: string;
  forecast_daily_avg: number;
  horizon_days: number;
  current_usable_stock: number;
  expiring_within_horizon_units: number;
  min_safety_stock: number;
  emergency_reserve_units: number;
  confirmed_incoming_po_units: number;
  approved_incoming_transfer_units: number;
  draft_po_units: number;
  gross_requirement_units: number;
  net_shortfall_before_redistribution: number;
  feasible_intra_hospital_units: number;
  feasible_inter_hospital_units: number;
  remaining_unmet_demand: number;
  parallel_urgent_procurement: boolean;
  decision_path:
    | "INTRA_RESOLVED"
    | "INTER_RESOLVED"
    | "PROCURE_REMAINING"
    | "PARALLEL_URGENT"
    | "COVERED_BY_INCOMING"
    | string;
  recommended_order_qty: number;
  recommended_order_date: string;
  expected_delivery_date: string;
  predicted_stockout_date: string | null;
  days_of_supply: number | null;
  urgency_level: "CRITICAL" | "HIGH" | "MODERATE" | "LOW" | string;
  shortage_risk_if_no_action: string;
  quantity_explanation: string;
  preferred_supplier_id: number;
  preferred_supplier_code: string;
  preferred_supplier_name: string;
  preferred_supplier_reliability: number;
  preferred_supplier_lead_days: number;
  estimated_unit_cost_usd: number;
  estimated_purchase_cost_usd: number;
  supplier_options: SupplierOfferComparison[];
  has_existing_draft_po: boolean;
  has_confirmed_incoming_po: boolean;
}

export interface ProcurementSummaryMetrics {
  total_medicines_evaluated: number;
  recommendations_count: number;
  urgent_recommendations_count: number;
  parallel_urgent_count: number;
  covered_by_redistribution_count: number;
  covered_by_incoming_count: number;
  total_recommended_units: number;
  estimated_total_budget_usd: number;
  draft_pos_count: number;
  confirmed_incoming_pos_count: number;
  received_pos_count: number;
  avg_supplier_reliability_score: number;
}

export interface ProcurementPlanResponse {
  hospital_code: string;
  hospital_name: string;
  scope_type: "HOSPITAL" | "DEPARTMENT" | string;
  scope_department_id: number | null;
  scope_department_name: string | null;
  horizon_days: number;
  summary: ProcurementSummaryMetrics;
  recommendations: ProcurementRecommendationItem[];
  supplier_scorecards: SupplierScorecard[];
}

export interface CreateDraftPurchaseOrderPayload {
  medicine_id: number;
  supplier_id: number;
  quantity_ordered: number;
  priority?: "EMERGENCY" | "EXPEDITED" | "STANDARD";
  department_id?: number | null;
  notes?: string;
  auto_approve?: boolean;
}

export interface PurchaseOrderActionResponse extends PurchaseOrder {
  created_batch_number: string | null;
  created_batch_id: number | null;
  message: string;
}

export interface CopilotMessageTurn {
  role: "user" | "assistant";
  content: string;
}

export interface ExplainContext {
  recommendation_type:
    | "stockout"
    | "expiry"
    | "internal_transfer"
    | "external_exchange"
    | "procurement";
  medicine_id?: number | null;
  medicine_name?: string | null;
  batch_id?: number | null;
  department_id?: number | null;
  transfer_id?: number | null;
}

export interface CopilotChatRequest {
  message: string;
  current_page: string;
  history: CopilotMessageTurn[];
  explain_context?: ExplainContext | null;
}

export interface CopilotTable {
  title: string;
  columns: string[];
  rows: string[][];
}

export interface CopilotActionLink {
  label: string;
  route: string;
}

export interface CopilotDataSource {
  tool_name: string;
  summary: string;
  retrieved_at: string;
}

export interface CopilotKeyMetric {
  label: string;
  value: string;
}

export interface CopilotChatResponse {
  answer: string;
  engine: "gemini" | "deterministic_fallback" | "guardrail" | string;
  model_used: string | null;
  hospital_code: string;
  hospital_name: string;
  key_metrics: CopilotKeyMetric[];
  tables: CopilotTable[];
  recommended_actions: string[];
  page_links: CopilotActionLink[];
  data_sources: CopilotDataSource[];
  suggested_followups: string[];
  timestamp: string;
}

export interface CopilotSuggestionsResponse {
  current_page: string;
  hospital_code: string;
  suggestions: string[];
  gemini_configured: boolean;
  model_name: string;
}
