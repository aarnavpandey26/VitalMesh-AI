import math
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, joinedload

from app.api.deps import ActiveSession, require_permission, resolve_department_scope
from app.core.database import get_db
from app.models import (
    DailyConsumption,
    Department,
    DepartmentSafetyStock,
    Hospital,
    InternalTransfer,
    InventoryBatch,
    Medicine,
    PurchaseOrder,
    Supplier,
    TransferRequest,
)
from app.schemas.expiry_rescue import (
    OutboundExpiryRescueProposalRequest,
    PredictiveExpiryRescueResponse,
)
from app.schemas.intelligence import (
    BacktestSummary,
    ConsumptionForecastChartPoint,
    CriticalityExposureItem,
    CriticalMedicineAlert,
    DepartmentPerformanceItem,
    GlobalSearchResponse,
    GlobalSearchResult,
    ImpactAnalyticsResponse,
    InventoryDepletionChartPoint,
    MedicineForecastDetailResponse,
    NotificationItem,
    NotificationsResponse,
    PortfolioBacktestMetrics,
    StockoutForecastItem,
    StockoutForecastsResponse,
    SupplierPerformanceItem,
)
from app.schemas.inter_hospital import ExternalTransferRead
from app.schemas.inventory import ConsumptionPoint
from app.schemas.simulation import WhatIfSimulationRequest, WhatIfSimulationResponse
from app.services import expiry_rescue_service, simulation_service
from app.services.forecasting import (
    FefoLot,
    ForecastAnalysisResult,
    ScheduledDelivery,
    run_medicine_forecast,
)
from app.services.geo import haversine_km

router = APIRouter(tags=["Intelligence, Network & Insights"])


def _compute_scoped_forecasts(
    db: Session,
    hosp: Hospital,
    *,
    horizon_days: int,
    department_id: int | None = None,
    medicine_id_filter: int | None = None,
) -> tuple[Department | None, list[tuple[StockoutForecastItem, ForecastAnalysisResult]]]:
    """Compute genuine deterministic forecasts hospital-wide or for a single department."""
    today = date.today()
    cutoff_90d = today - timedelta(days=89)
    cutoff_30d = today - timedelta(days=29)

    scope_dept: Department | None = None
    if department_id is not None:
        scope_dept = (
            db.query(Department)
            .filter(Department.id == department_id, Department.hospital_id == hosp.id)
            .first()
        )
        if not scope_dept:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Department not found within the active hospital.",
            )

    med_query = db.query(Medicine)
    if medicine_id_filter is not None:
        med_query = med_query.filter(Medicine.id == medicine_id_filter)
    medicines = med_query.order_by(Medicine.id.asc()).all()
    if medicine_id_filter is not None and not medicines:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine not found.")

    # Load FEFO batches in scope
    batch_query = (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.department), joinedload(InventoryBatch.supplier))
        .filter(InventoryBatch.hospital_id == hosp.id)
    )
    if scope_dept is not None:
        batch_query = batch_query.filter(InventoryBatch.department_id == scope_dept.id)
    if medicine_id_filter is not None:
        batch_query = batch_query.filter(InventoryBatch.medicine_id == medicine_id_filter)
    batches = batch_query.order_by(InventoryBatch.expiry_date.asc(), InventoryBatch.id.asc()).all()

    # Active reservations (internal for dept-scoped + external APPROVED for both dept & hospital scope)
    reserved_by_batch: dict[int, int] = defaultdict(int)
    if scope_dept is not None:
        for r in (
            db.query(
                InternalTransfer.batch_id.label("batch_id"),
                func.coalesce(func.sum(InternalTransfer.quantity_reserved), 0).label("reserved"),
            )
            .filter(
                InternalTransfer.hospital_id == hosp.id,
                InternalTransfer.source_department_id == scope_dept.id,
                InternalTransfer.status == "APPROVED",
                InternalTransfer.quantity_reserved > 0,
            )
            .group_by(InternalTransfer.batch_id)
            .all()
        ):
            reserved_by_batch[r.batch_id] += int(r.reserved or 0)

    ext_res_q = db.query(
        TransferRequest.batch_id.label("batch_id"),
        func.coalesce(func.sum(TransferRequest.quantity_reserved), 0).label("reserved"),
    ).filter(
        TransferRequest.source_hospital_id == hosp.id,
        TransferRequest.status == "APPROVED",
        TransferRequest.quantity_reserved > 0,
        TransferRequest.batch_id.isnot(None),
    )
    if scope_dept is not None:
        ext_res_q = ext_res_q.filter(TransferRequest.source_department_id == scope_dept.id)
    for r in ext_res_q.group_by(TransferRequest.batch_id).all():
        if r.batch_id is not None:
            reserved_by_batch[r.batch_id] += int(r.reserved or 0)

    lots_by_med: dict[int, list[FefoLot]] = defaultdict(list)
    depts_by_med: dict[int, set[str]] = defaultdict(set)
    supplier_lt_by_med: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for b in batches:
        usable_qty = max(0.0, float(b.quantity_on_hand) - float(reserved_by_batch.get(b.id, 0)))
        lots_by_med[b.medicine_id].append(FefoLot(expiry_date=b.expiry_date, quantity=usable_qty))
        depts_by_med[b.medicine_id].add(b.department.code)
        lt_std = max(0.3, (b.supplier.max_lead_time_days - b.supplier.min_lead_time_days) / 4.0)
        supplier_lt_by_med[b.medicine_id].append((float(b.supplier.avg_lead_time_days), lt_std))

    # Load configured per-department safety stock policies
    safety_query = db.query(DepartmentSafetyStock).filter(DepartmentSafetyStock.hospital_id == hosp.id)
    if scope_dept is not None:
        safety_query = safety_query.filter(DepartmentSafetyStock.department_id == scope_dept.id)
    if medicine_id_filter is not None:
        safety_query = safety_query.filter(DepartmentSafetyStock.medicine_id == medicine_id_filter)
    safety_by_med: dict[int, int] = defaultdict(int)
    for pol in safety_query.all():
        safety_by_med[pol.medicine_id] += pol.min_safety_stock

    # Load 90-day daily consumption records in scope
    cons_query = db.query(
        DailyConsumption.medicine_id.label("medicine_id"),
        DailyConsumption.record_date.label("record_date"),
        func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
    ).filter(
        DailyConsumption.hospital_id == hosp.id,
        DailyConsumption.record_date >= cutoff_90d,
    )
    if scope_dept is not None:
        cons_query = cons_query.filter(DailyConsumption.department_id == scope_dept.id)
    if medicine_id_filter is not None:
        cons_query = cons_query.filter(DailyConsumption.medicine_id == medicine_id_filter)

    consumption_by_med: dict[int, dict[date, int]] = defaultdict(dict)
    for row in cons_query.group_by(DailyConsumption.medicine_id, DailyConsumption.record_date).all():
        consumption_by_med[row.medicine_id][row.record_date] = int(row.units or 0)

    # Department share of hospital 30d consumption (used to allocate incoming hospital POs cleanly without double counting)
    dept_share_by_med: dict[int, float] = {}
    if scope_dept is not None:
        hosp_30d = {
            r.medicine_id: float(r.units or 0)
            for r in db.query(
                DailyConsumption.medicine_id.label("medicine_id"),
                func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
            )
            .filter(DailyConsumption.hospital_id == hosp.id, DailyConsumption.record_date >= cutoff_30d)
            .group_by(DailyConsumption.medicine_id)
            .all()
        }
        for med in medicines:
            dept_u = sum(
                v for d, v in consumption_by_med.get(med.id, {}).items() if d >= cutoff_30d
            )
            tot_u = hosp_30d.get(med.id, 0.0)
            dept_share_by_med[med.id] = (dept_u / tot_u) if tot_u > 0 else 0.0

    # Load confirmed incoming Purchase Orders & Inbound Transfers
    po_query = db.query(PurchaseOrder).filter(
        PurchaseOrder.hospital_id == hosp.id,
        PurchaseOrder.status.in_(["APPROVED", "SUBMITTED", "IN_TRANSIT", "DELAYED"]),
    )
    tr_query = db.query(TransferRequest).filter(
        TransferRequest.destination_hospital_id == hosp.id,
        TransferRequest.status.in_(["APPROVED", "DISPATCHED", "IN_TRANSIT"]),
    )
    if medicine_id_filter is not None:
        po_query = po_query.filter(PurchaseOrder.medicine_id == medicine_id_filter)
        tr_query = tr_query.filter(TransferRequest.medicine_id == medicine_id_filter)

    deliveries_by_med: dict[int, list[ScheduledDelivery]] = defaultdict(list)
    med_shelf_life = {m.id: m.shelf_life_days for m in medicines}

    for po in po_query.all():
        share = dept_share_by_med.get(po.medicine_id, 1.0) if scope_dept is not None else 1.0
        qty = round(po.quantity_ordered * share)
        if qty <= 0:
            continue
        eta = po.expected_delivery_date
        if eta <= today:
            eta = today + timedelta(days=max(2, po.lead_time_days // 2))
        deliveries_by_med[po.medicine_id].append(
            ScheduledDelivery(
                delivery_date=eta,
                quantity=float(qty),
                shelf_life_days=med_shelf_life.get(po.medicine_id, 365),
                source_label=po.po_number,
            )
        )

    for tr in tr_query.all():
        share = dept_share_by_med.get(tr.medicine_id, 1.0) if scope_dept is not None else 1.0
        base_qty = tr.quantity_dispatched if tr.quantity_dispatched > 0 else (tr.quantity_approved or tr.quantity_requested)
        qty = round(base_qty * share)
        if qty <= 0:
            continue
        eta_days = max(1, math.ceil(tr.estimated_transit_hours / 24.0))
        deliveries_by_med[tr.medicine_id].append(
            ScheduledDelivery(
                delivery_date=today + timedelta(days=eta_days),
                quantity=float(qty),
                shelf_life_days=med_shelf_life.get(tr.medicine_id, 365),
                source_label=tr.transfer_code,
            )
        )

    # Include dispatched intra-hospital transfers heading into the scoped department
    if scope_dept is not None:
        int_in_q = db.query(InternalTransfer).filter(
            InternalTransfer.hospital_id == hosp.id,
            InternalTransfer.destination_department_id == scope_dept.id,
            InternalTransfer.status == "DISPATCHED",
        )
        if medicine_id_filter is not None:
            int_in_q = int_in_q.filter(InternalTransfer.medicine_id == medicine_id_filter)
        for itr in int_in_q.all():
            if itr.quantity_dispatched > 0:
                deliveries_by_med[itr.medicine_id].append(
                    ScheduledDelivery(
                        delivery_date=today + timedelta(days=1),
                        quantity=float(itr.quantity_dispatched),
                        shelf_life_days=max(1, (itr.donor_expiry_date - today).days),
                        source_label=itr.transfer_code,
                    )
                )

    # Default network supplier lead time fallback if a medicine has no current batches in scope
    avg_net_lt = db.query(func.avg(Supplier.avg_lead_time_days)).scalar() or 3.0

    results: list[tuple[StockoutForecastItem, ForecastAnalysisResult]] = []
    for med in medicines:
        if scope_dept is not None:
            has_presence = (
                med.id in lots_by_med
                or safety_by_med.get(med.id, 0) > 0
                or len(consumption_by_med.get(med.id, {})) > 0
            )
            if not has_presence and medicine_id_filter is None:
                continue

        lt_pairs = supplier_lt_by_med.get(med.id)
        if lt_pairs:
            avg_lt = mean(p[0] for p in lt_pairs)
            lt_std = mean(p[1] for p in lt_pairs)
        else:
            avg_lt = float(avg_net_lt)
            lt_std = 0.75

        analysis = run_medicine_forecast(
            consumption_by_date=consumption_by_med.get(med.id, {}),
            fefo_lots=lots_by_med.get(med.id, []),
            scheduled_deliveries=deliveries_by_med.get(med.id, []),
            criticality=med.criticality,
            supplier_lead_time_days=avg_lt,
            lead_time_std_days=lt_std,
            configured_safety_stock=safety_by_med.get(med.id, 0),
            today=today,
            horizon_days=horizon_days,
        )

        if analysis.observed_days == 0:
            risk_expl = (
                "No consumption history recorded yet, so daily usage cannot be estimated."
            )
        elif analysis.insufficient_history:
            risk_expl = (
                f"Only {analysis.observed_days} day(s) of usage recorded; forecast is preliminary."
            )
        elif analysis.predicted_stockout_date is not None:
            risk_expl = (
                f"Usable stock ({analysis.current_usable_stock} {med.unit_of_measure}s) covers "
                f"{analysis.days_of_usable_supply:.1f} days at {analysis.forecast_daily_avg:.1f}/day, "
                f"running out before the {analysis.supplier_lead_time_days:.0f}-day supplier delivery window."
            )
        elif analysis.expiring_within_horizon_units > 0:
            risk_expl = (
                f"{analysis.expiring_within_horizon_units} {med.unit_of_measure}(s) expire within "
                f"{horizon_days} days, reducing usable supply."
            )
        elif analysis.spike_detected:
            risk_expl = (
                f"Recent usage jumped +{analysis.spike_magnitude_pct:.0f}% above baseline "
                f"({analysis.forecast_daily_avg:.1f}/day expected)."
            )
        else:
            risk_expl = (
                f"Usable stock ({analysis.current_usable_stock} {med.unit_of_measure}s) covers "
                f"{horizon_days}-day projected demand ({analysis.projected_horizon_demand:.0f} units)."
            )

        item = StockoutForecastItem(
            medicine_id=med.id,
            ndc_code=med.ndc_code,
            medicine_name=med.name,
            strength=med.strength,
            dosage_form=med.dosage_form,
            therapeutic_class=med.therapeutic_class,
            criticality=med.criticality,
            unit_of_measure=med.unit_of_measure,
            units_on_hand=analysis.current_usable_stock,
            confirmed_incoming_units=analysis.confirmed_incoming_units,
            expiring_within_horizon_units=analysis.expiring_within_horizon_units,
            projected_ending_stock=analysis.projected_ending_stock,
            ma_7=analysis.ma_7,
            ma_30=analysis.ma_30,
            ewma_daily=analysis.ewma_daily,
            forecast_daily_avg=analysis.forecast_daily_avg,
            projected_horizon_demand=analysis.projected_horizon_demand,
            trend_direction=analysis.trend_direction,
            trend_slope_weekly_pct=analysis.trend_slope_weekly_pct,
            demand_std_30d=analysis.demand_std_30d,
            coefficient_of_variation=analysis.coefficient_of_variation,
            spike_detected=analysis.spike_detected,
            spike_magnitude_pct=analysis.spike_magnitude_pct,
            supplier_lead_time_days=analysis.supplier_lead_time_days,
            configured_safety_stock=safety_by_med.get(med.id, 0),
            calculated_safety_stock=analysis.calculated_safety_stock,
            reorder_point=analysis.reorder_point,
            days_of_supply=analysis.days_of_usable_supply,
            predicted_stockout_date=analysis.predicted_stockout_date,
            stockout_within_horizon=analysis.stockout_within_horizon,
            urgency_score=analysis.urgency_score,
            risk_level=analysis.risk_level,
            confidence_level=analysis.confidence_level,
            confidence_score=analysis.confidence_score,
            recommended_action=analysis.recommended_action,
            recommended_order_qty=analysis.recommended_order_qty,
            risk_explanation=risk_expl,
            observed_days=analysis.observed_days,
            missing_days_30d=analysis.missing_days_30d,
            zero_consumption=analysis.zero_consumption,
            insufficient_history=analysis.insufficient_history,
            backtest=BacktestSummary(
                test_days=analysis.backtest.test_days,
                mae=analysis.backtest.mae,
                rmse=analysis.backtest.rmse,
                mape_pct=analysis.backtest.mape_pct,
                wape_pct=analysis.backtest.wape_pct,
                bias=analysis.backtest.bias,
            ),
            departments_holding=sorted(depts_by_med.get(med.id, set())),
        )
        results.append((item, analysis))

    results.sort(
        key=lambda pair: (
            -pair[0].urgency_score,
            pair[0].days_of_supply if pair[0].days_of_supply is not None else 99999.0,
            pair[0].medicine_name.lower(),
        )
    )
    return scope_dept, results


@router.get("/intelligence/forecasts", response_model=StockoutForecastsResponse)
def get_stockout_forecasts(
    horizon_days: int = Query(default=30, ge=7, le=30),
    department_id: int | None = Query(default=None),
    risk: str | None = Query(default=None),
    search: str | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> StockoutForecastsResponse:
    """
    Genuine deterministic predictive stockout intelligence engine across 7, 14, or 30 days
    for either hospital-wide or department-wise scope, with walk-forward backtest error metrics.
    """
    hosp = session.active_hospital
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    scope_dept, pairs = _compute_scoped_forecasts(
        db, hosp, horizon_days=horizon_days, department_id=scoped_dept_id
    )
    all_items = [p[0] for p in pairs]

    # Portfolio backtest summary across medicines with valid walk-forward backtests
    bt_items = [i.backtest for i in all_items if i.backtest.test_days > 0]
    if bt_items:
        mape_vals = [b.mape_pct for b in bt_items if b.mape_pct is not None]
        wape_vals = [b.wape_pct for b in bt_items if b.wape_pct is not None]
        portfolio_bt = PortfolioBacktestMetrics(
            medicines_backtested=len(bt_items),
            holdout_days=max(b.test_days for b in bt_items),
            avg_mae=round(mean(b.mae for b in bt_items), 2),
            avg_rmse=round(mean(b.rmse for b in bt_items), 2),
            avg_mape_pct=round(mean(mape_vals), 1) if mape_vals else None,
            avg_wape_pct=round(mean(wape_vals), 1) if wape_vals else None,
            avg_bias=round(mean(b.bias for b in bt_items), 2),
        )
    else:
        portfolio_bt = PortfolioBacktestMetrics(
            medicines_backtested=0,
            holdout_days=0,
            avg_mae=0.0,
            avg_rmse=0.0,
            avg_mape_pct=None,
            avg_wape_pct=None,
            avg_bias=0.0,
        )

    critical_alerts = [
        CriticalMedicineAlert(
            medicine_id=i.medicine_id,
            medicine_name=i.medicine_name,
            strength=i.strength,
            criticality=i.criticality,
            urgency_score=i.urgency_score,
            days_of_supply=i.days_of_supply,
            predicted_stockout_date=i.predicted_stockout_date,
            supplier_lead_time_days=i.supplier_lead_time_days,
            confirmed_incoming_units=i.confirmed_incoming_units,
            expiring_within_horizon_units=i.expiring_within_horizon_units,
            recommended_action=i.recommended_action,
        )
        for i in all_items
        if i.risk_level in {"CRITICAL", "HIGH"} or (i.criticality == "CRITICAL" and i.urgency_score >= 35)
    ][:6]

    filtered = all_items
    if risk:
        filtered = [i for i in filtered if i.risk_level == risk.upper()]
    if search:
        needle = search.strip().lower()
        filtered = [
            i
            for i in filtered
            if needle in i.medicine_name.lower()
            or needle in i.therapeutic_class.lower()
            or needle in i.strength.lower()
            or needle in i.ndc_code.lower()
        ]

    return StockoutForecastsResponse(
        hospital_code=hosp.code,
        hospital_name=hosp.name,
        scope_type="DEPARTMENT" if scope_dept else "HOSPITAL",
        scope_department_id=scope_dept.id if scope_dept else None,
        scope_department_name=scope_dept.name if scope_dept else None,
        horizon_days=horizon_days,
        total_medicines_evaluated=len(all_items),
        critical_risk_count=sum(1 for i in all_items if i.risk_level == "CRITICAL"),
        high_risk_count=sum(1 for i in all_items if i.risk_level == "HIGH"),
        watch_risk_count=sum(1 for i in all_items if i.risk_level == "WATCH"),
        stockouts_within_horizon=sum(1 for i in all_items if i.stockout_within_horizon),
        total_confirmed_incoming_units=sum(i.confirmed_incoming_units for i in all_items),
        total_expiring_in_horizon_units=sum(i.expiring_within_horizon_units for i in all_items),
        portfolio_backtest=portfolio_bt,
        critical_alerts=critical_alerts,
        items=filtered,
    )


@router.get("/intelligence/forecasts/{medicine_id}", response_model=MedicineForecastDetailResponse)
def get_medicine_forecast_detail(
    medicine_id: int,
    horizon_days: int = Query(default=30, ge=7, le=30),
    department_id: int | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> MedicineForecastDetailResponse:
    """Return historical vs predicted consumption series and projected FEFO usable inventory depletion curve."""
    hosp = session.active_hospital
    scoped_dept_id = resolve_department_scope(session, department_id, db)
    scope_dept, pairs = _compute_scoped_forecasts(
        db,
        hosp,
        horizon_days=horizon_days,
        department_id=scoped_dept_id,
        medicine_id_filter=medicine_id,
    )
    if not pairs:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Medicine forecast not found.")

    item, analysis = pairs[0]
    backtest_by_date = {p.record_date: p.predicted for p in analysis.backtest.points}

    consumption_chart: list[ConsumptionForecastChartPoint] = []
    for d, actual in zip(analysis.historical_dates, analysis.historical_actuals):
        consumption_chart.append(
            ConsumptionForecastChartPoint(
                date=d,
                actual_consumption=actual,
                backtest_predicted=backtest_by_date.get(d),
                forecast_predicted=None,
            )
        )
    for point in analysis.depletion_curve:
        consumption_chart.append(
            ConsumptionForecastChartPoint(
                date=point.forecast_date,
                actual_consumption=None,
                backtest_predicted=None,
                forecast_predicted=point.predicted_demand,
            )
        )

    depletion_chart = [
        InventoryDepletionChartPoint(
            date=p.forecast_date,
            day_index=p.day_index,
            predicted_demand=p.predicted_demand,
            incoming_units=p.incoming_units,
            expiring_units=p.expiring_units,
            projected_usable_stock=p.projected_usable_stock,
            cumulative_shortfall=p.cumulative_shortfall,
        )
        for p in analysis.depletion_curve
    ]

    return MedicineForecastDetailResponse(
        hospital_code=hosp.code,
        scope_label=f"{scope_dept.name} ({scope_dept.code})" if scope_dept else f"{hosp.name} (Hospital-Wide)",
        horizon_days=horizon_days,
        item=item,
        consumption_chart=consumption_chart,
        depletion_chart=depletion_chart,
    )


@router.get("/intelligence/expiry-rescue", response_model=PredictiveExpiryRescueResponse)
def get_expiry_rescue(
    window_days: int = Query(default=90, ge=15, le=365),
    risk: str | None = Query(default=None),
    search: str | None = Query(default=None),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> PredictiveExpiryRescueResponse:
    """
    Phase 7 batch-level predictive expiry intelligence & rescue engine.
    Simulates FEFO batch competition, separates predicted vs. actual wastage,
    and recommends internal-first, external-second rescue targets without double allocation.
    """
    return expiry_rescue_service.get_predictive_expiry_rescue(
        db,
        active_hospital=session.active_hospital,
        window_days=window_days,
        risk_filter=risk,
        search=search,
    )


@router.post(
    "/intelligence/expiry-rescue/propose-external",
    response_model=ExternalTransferRead,
    status_code=status.HTTP_201_CREATED,
)
def propose_outbound_expiry_rescue(
    payload: OutboundExpiryRescueProposalRequest,
    session: ActiveSession = Depends(require_permission("transfers:write")),
    db: Session = Depends(get_db),
) -> ExternalTransferRead:
    """
    Propose an outbound external expiry rescue transfer from an expiring batch in the active hospital
    to a peer hospital, reusing the existing TransferRequest lifecycle and audit trail.
    """
    return expiry_rescue_service.propose_outbound_expiry_rescue_transfer(
        db,
        active_hospital=session.active_hospital,
        actor_email=session.user.email,
        actor_role=session.user.role,
        payload=payload,
    )


@router.post("/intelligence/simulate", response_model=WhatIfSimulationResponse)
def run_what_if_simulation(
    payload: WhatIfSimulationRequest,
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> WhatIfSimulationResponse:
    """
    Phase 10 Read-Only What-If Stress-Test Simulator.
    Reuses actual forecasting and redistribution engines in memory; NEVER modifies live inventory.
    """
    return simulation_service.run_what_if_simulation(
        db,
        active_hospital=session.active_hospital,
        payload=payload,
    )


@router.get("/analytics/impact", response_model=ImpactAnalyticsResponse)
def get_impact_analytics(
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> ImpactAnalyticsResponse:
    """Compute real 90-day supply reliability, wastage exposure, transfer impact, and supplier KPIs."""
    hosp = session.active_hospital
    today = date.today()
    cutoff_90d = today - timedelta(days=89)

    trend_rows = (
        db.query(
            DailyConsumption.record_date.label("record_date"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("total_units"),
            func.coalesce(
                func.sum(case((DailyConsumption.stockout_occurred.is_(True), 1), else_=0)),
                0,
            ).label("stockouts"),
            func.count(DailyConsumption.id).label("records_count"),
        )
        .filter(
            DailyConsumption.hospital_id == hosp.id,
            DailyConsumption.record_date >= cutoff_90d,
        )
        .group_by(DailyConsumption.record_date)
        .order_by(DailyConsumption.record_date.asc())
        .all()
    )

    series = [
        ConsumptionPoint(
            record_date=r.record_date,
            total_units_consumed=int(r.total_units or 0),
            stockout_events=int(r.stockouts or 0),
        )
        for r in trend_rows
    ]
    total_units_90d = sum(p.total_units_consumed for p in series)
    total_stockouts_90d = sum(p.stockout_events for p in series)
    total_records_90d = sum(int(r.records_count or 0) for r in trend_rows)
    fulfillment_pct = (
        round((1.0 - (total_stockouts_90d / total_records_90d)) * 100.0, 2)
        if total_records_90d > 0
        else 100.0
    )

    batches = (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.medicine))
        .filter(InventoryBatch.hospital_id == hosp.id)
        .all()
    )

    crit_tiers = ["CRITICAL", "HIGH", "MEDIUM", "STANDARD"]
    crit_map = {t: {"val": 0.0, "risk": 0.0, "low": 0, "exp": 0} for t in crit_tiers}
    expiry_value_at_risk = 0.0
    for b in batches:
        val = b.quantity_on_hand * b.unit_cost_usd
        entry = crit_map[b.medicine.criticality]
        entry["val"] += val
        if b.status in {"LOW_STOCK", "CRITICAL_LOW"}:
            entry["low"] += 1
        if (b.expiry_date - today).days <= 30:
            entry["exp"] += 1
            entry["risk"] += val
            expiry_value_at_risk += val

    criticality_exposure = [
        CriticalityExposureItem(
            criticality=t,
            inventory_value_usd=round(crit_map[t]["val"], 2),
            at_risk_value_usd=round(crit_map[t]["risk"], 2),
            low_or_critical_batches=crit_map[t]["low"],
            expiring_batches=crit_map[t]["exp"],
        )
        for t in crit_tiers
    ]

    # Value protected by approved/in-transit/completed transfers
    transfers = (
        db.query(TransferRequest)
        .options(joinedload(TransferRequest.medicine))
        .filter(
            or_(
                TransferRequest.source_hospital_id == hosp.id,
                TransferRequest.destination_hospital_id == hosp.id,
            ),
            TransferRequest.status.in_(["APPROVED", "IN_TRANSIT", "COMPLETED"]),
        )
        .all()
    )
    transfer_value = round(sum(t.quantity_requested * t.medicine.unit_cost_usd for t in transfers), 2)

    # Measured transfers (deduplicated: internal vs. external counted separately and summed cleanly)
    completed_int = (
        db.query(InternalTransfer)
        .options(joinedload(InternalTransfer.medicine))
        .filter(
            InternalTransfer.hospital_id == hosp.id,
            InternalTransfer.status.in_(["RECEIVED", "COMPLETED"]),
        )
        .all()
    )
    completed_ext = (
        db.query(TransferRequest)
        .options(joinedload(TransferRequest.medicine))
        .filter(
            or_(
                TransferRequest.source_hospital_id == hosp.id,
                TransferRequest.destination_hospital_id == hosp.id,
            ),
            TransferRequest.status.in_(["RECEIVED", "COMPLETED"]),
        )
        .all()
    )

    units_int = sum(int(t.quantity_received or t.quantity_dispatched or t.quantity_requested) for t in completed_int)
    units_ext = sum(int(t.quantity_received or t.quantity_dispatched or t.quantity_requested) for t in completed_ext)
    total_redist = units_int + units_ext
    int_share_pct = round((units_int / total_redist) * 100.0, 1) if total_redist > 0 else 0.0
    ext_share_pct = round((units_ext / total_redist) * 100.0, 1) if total_redist > 0 else 0.0

    int_hours = [round(t.transfer_time_minutes / 60.0, 2) for t in completed_int if t.transfer_time_minutes]
    ext_hours = [round(t.estimated_transit_hours, 2) for t in completed_ext if t.estimated_transit_hours]
    avg_int_hrs = round(mean(int_hours), 2) if int_hours else None
    avg_ext_hrs = round(mean(ext_hours), 2) if ext_hours else None

    # Estimated procurement cost avoided = redistributed units * unit cost (never double-counted)
    avoided_int_usd = sum(
        int(t.quantity_received or t.quantity_dispatched or t.quantity_requested) * t.medicine.unit_cost_usd
        for t in completed_int
    )
    avoided_ext_usd = sum(
        int(t.quantity_received or t.quantity_dispatched or t.quantity_requested) * t.medicine.unit_cost_usd
        for t in completed_ext
        if t.destination_hospital_id == hosp.id
    )
    est_proc_cost_avoided = round(avoided_int_usd + avoided_ext_usd, 2)

    # Estimated expiry units recoverable (from live FEFO expiry rescue engine)
    er_live = expiry_rescue_service.get_predictive_expiry_rescue(
        db, active_hospital=hosp, window_days=90
    )
    units_rescued_expiry = int(er_live.total_recoverable_units)

    # Estimated shortages prevented = completed internal transfers + completed inbound external transfers
    est_shortages_prevented = len(completed_int) + sum(
        1 for t in completed_ext if t.destination_hospital_id == hosp.id
    )

    # Department-wise performance (30d dispensing, stockouts, batches, health score)
    cutoff_30d = today - timedelta(days=29)
    dept_30d_rows = {
        r.department_id: (int(r.units or 0), int(r.stockouts or 0))
        for r in db.query(
            DailyConsumption.department_id.label("department_id"),
            func.coalesce(func.sum(DailyConsumption.units_consumed), 0).label("units"),
            func.coalesce(
                func.sum(case((DailyConsumption.stockout_occurred.is_(True), 1), else_=0)),
                0,
            ).label("stockouts"),
        )
        .filter(DailyConsumption.hospital_id == hosp.id, DailyConsumption.record_date >= cutoff_30d)
        .group_by(DailyConsumption.department_id)
        .all()
    }
    depts = db.query(Department).filter(Department.hospital_id == hosp.id).order_by(Department.id.asc()).all()
    batches_by_dept: dict[int, list[InventoryBatch]] = defaultdict(list)
    for b in batches:
        batches_by_dept[b.department_id].append(b)
    comp_tr_by_dept: dict[int, int] = defaultdict(int)
    for t in completed_int:
        comp_tr_by_dept[t.destination_department_id] += 1

    dept_perf: list[DepartmentPerformanceItem] = []
    for d in depts:
        dbatches = batches_by_dept[d.id]
        u30, so30 = dept_30d_rows.get(d.id, (0, 0))
        low_c = sum(1 for b in dbatches if b.status in {"LOW_STOCK", "CRITICAL_LOW"})
        exp_c = sum(1 for b in dbatches if (b.expiry_date - today).days <= 30)
        tot_l = max(len(dbatches), 1)
        h_score = max(
            0,
            min(100, 40 - min(40, round((low_c / tot_l) * 65)) + 30 - min(30, round((exp_c / tot_l) * 50)) + 26),
        )
        dept_perf.append(
            DepartmentPerformanceItem(
                department_id=d.id,
                department_code=d.code,
                department_name=d.name,
                units_dispensed_30d=u30,
                stockout_events_30d=so30,
                active_batches=len(dbatches),
                expiring_batches=exp_c,
                completed_transfers=comp_tr_by_dept[d.id],
                health_score=h_score,
            )
        )

    # Supplier performance
    suppliers = db.query(Supplier).order_by(Supplier.avg_lead_time_days.asc()).all()
    batch_by_sup: dict[int, int] = defaultdict(int)
    for b in batches:
        batch_by_sup[b.supplier_id] += 1

    sup_perf = [
        SupplierPerformanceItem(
            supplier_code=s.code,
            supplier_name=s.name,
            avg_lead_time_days=s.avg_lead_time_days,
            on_time_reliability_pct=round(s.on_time_reliability * 100.0, 1),
            distance_km=haversine_km(hosp.latitude, hosp.longitude, s.latitude, s.longitude),
            active_batches=batch_by_sup[s.id],
        )
        for s in suppliers
    ]
    avg_lt = round(sum(s.avg_lead_time_days for s in suppliers) / len(suppliers), 1) if suppliers else 0.0

    return ImpactAnalyticsResponse(
        hospital_code=hosp.code,
        hospital_name=hosp.name,
        units_dispensed_90d=total_units_90d,
        stockout_events_90d=total_stockouts_90d,
        fulfillment_rate_pct=fulfillment_pct,
        value_protected_by_transfers_usd=transfer_value,
        expiry_value_at_risk_usd=round(expiry_value_at_risk, 2),
        avg_supplier_lead_time_days=avg_lt,
        completed_internal_transfers=len(completed_int),
        completed_external_transfers=len(completed_ext),
        units_redistributed_internal=units_int,
        units_redistributed_external=units_ext,
        total_units_redistributed=total_redist,
        internal_fulfilment_share_pct=int_share_pct,
        external_fulfilment_share_pct=ext_share_pct,
        avg_internal_transfer_hours=avg_int_hrs,
        avg_external_transfer_hours=avg_ext_hrs,
        units_rescued_from_expiry=units_rescued_expiry,
        estimated_shortages_prevented=est_shortages_prevented,
        estimated_procurement_cost_avoided_usd=est_proc_cost_avoided,
        department_performance=dept_perf,
        consumption_trend_90d=series,
        criticality_exposure=criticality_exposure,
        supplier_performance=sup_perf,
    )


@router.get("/search", response_model=GlobalSearchResponse)
def global_search(
    q: str = Query(..., min_length=2, max_length=80),
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> GlobalSearchResponse:
    """Search across hospital-scoped batches, medicines, departments, suppliers, POs, and transfers."""
    hosp = session.active_hospital
    needle = f"%{q.strip()}%"
    results: list[GlobalSearchResult] = []

    meds = (
        db.query(Medicine)
        .filter(
            or_(
                Medicine.name.ilike(needle),
                Medicine.generic_name.ilike(needle),
                Medicine.therapeutic_class.ilike(needle),
                Medicine.ndc_code.ilike(needle),
            )
        )
        .limit(5)
        .all()
    )
    for m in meds:
        results.append(
            GlobalSearchResult(
                id=f"med-{m.id}",
                type="Medicine",
                title=m.name,
                subtitle=f"{m.therapeutic_class} · NDC {m.ndc_code}",
                badge=m.criticality,
                target_route=f"/forecasts?q={m.generic_name}",
            )
        )

    batches = (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.medicine), joinedload(InventoryBatch.department))
        .filter(
            InventoryBatch.hospital_id == hosp.id,
            or_(
                InventoryBatch.batch_number.ilike(needle),
                InventoryBatch.medicine.has(Medicine.name.ilike(needle)),
            ),
        )
        .limit(5)
        .all()
    )
    for b in batches:
        results.append(
            GlobalSearchResult(
                id=f"batch-{b.id}",
                type="Inventory Batch",
                title=f"{b.batch_number} · {b.medicine.name}",
                subtitle=f"{b.department.code} · {b.quantity_on_hand} units · Exp {b.expiry_date.isoformat()}",
                badge=b.status,
                target_route=f"/inventory?q={b.batch_number}",
            )
        )

    depts = (
        db.query(Department)
        .filter(
            Department.hospital_id == hosp.id,
            or_(
                Department.name.ilike(needle),
                Department.code.ilike(needle),
                Department.specialty.ilike(needle),
            ),
        )
        .limit(4)
        .all()
    )
    for d in depts:
        results.append(
            GlobalSearchResult(
                id=f"dept-{d.id}",
                type="Department",
                title=f"{d.code} · {d.name}",
                subtitle=f"{d.specialty} · {d.bed_count} beds",
                badge="CRITICAL CARE" if d.is_critical_care else None,
                target_route="/departments",
            )
        )

    suppliers = (
        db.query(Supplier)
        .filter(
            or_(
                Supplier.name.ilike(needle),
                Supplier.code.ilike(needle),
                Supplier.city.ilike(needle),
            )
        )
        .limit(3)
        .all()
    )
    for s in suppliers:
        results.append(
            GlobalSearchResult(
                id=f"sup-{s.id}",
                type="Supplier",
                title=s.name,
                subtitle=f"{s.city}, {s.state} · {s.avg_lead_time_days}d avg lead time",
                badge=s.contract_tier,
                target_route="/procurement",
            )
        )

    if "orders:read" in session.permissions:
        pos = (
            db.query(PurchaseOrder)
            .options(joinedload(PurchaseOrder.medicine))
            .filter(
                PurchaseOrder.hospital_id == hosp.id,
                or_(
                    PurchaseOrder.po_number.ilike(needle),
                    PurchaseOrder.medicine.has(Medicine.name.ilike(needle)),
                ),
            )
            .limit(3)
            .all()
        )
        for po in pos:
            results.append(
                GlobalSearchResult(
                    id=f"po-{po.id}",
                    type="Purchase Order",
                    title=f"{po.po_number} · {po.medicine.name}",
                    subtitle=f"{po.quantity_ordered} units · ETA {po.expected_delivery_date.isoformat()}",
                    badge=po.status,
                    target_route="/procurement",
                )
            )

    if "transfers:read" in session.permissions:
        transfers = (
            db.query(TransferRequest)
            .options(joinedload(TransferRequest.medicine))
            .filter(
                or_(
                    TransferRequest.source_hospital_id == hosp.id,
                    TransferRequest.destination_hospital_id == hosp.id,
                ),
                or_(
                    TransferRequest.transfer_code.ilike(needle),
                    TransferRequest.medicine.has(Medicine.name.ilike(needle)),
                ),
            )
            .limit(3)
            .all()
        )
        for tr in transfers:
            results.append(
                GlobalSearchResult(
                    id=f"tr-{tr.id}",
                    type="Transfer Request",
                    title=f"{tr.transfer_code} · {tr.medicine.name}",
                    subtitle=f"{tr.quantity_requested} units · {tr.distance_km} km",
                    badge=tr.status,
                    target_route="/transfers",
                )
            )

    # Search registered network hospitals (privacy-safe metadata only)
    peer_hosps = (
        db.query(Hospital)
        .filter(
            or_(
                Hospital.name.ilike(needle),
                Hospital.code.ilike(needle),
                Hospital.city.ilike(needle),
            )
        )
        .limit(3)
        .all()
    )
    for h in peer_hosps:
        results.append(
            GlobalSearchResult(
                id=f"hosp-{h.id}",
                type="Hospital",
                title=f"{h.name} ({h.code})",
                subtitle=f"{h.city}, {h.state} · {h.tier}",
                badge="Cold-Chain Hub" if h.is_cold_chain_hub else "Network Node",
                target_route="/network",
            )
        )

    # Search intra-hospital internal transfers
    int_trs = (
        db.query(InternalTransfer)
        .options(
            joinedload(InternalTransfer.medicine),
            joinedload(InternalTransfer.source_department),
            joinedload(InternalTransfer.destination_department),
        )
        .filter(
            InternalTransfer.hospital_id == hosp.id,
            or_(
                InternalTransfer.transfer_code.ilike(needle),
                InternalTransfer.medicine.has(Medicine.name.ilike(needle)),
            ),
        )
        .limit(3)
        .all()
    )
    for itr in int_trs:
        results.append(
            GlobalSearchResult(
                id=f"itr-{itr.id}",
                type="Internal Transfer",
                title=f"{itr.transfer_code} · {itr.medicine.name}",
                subtitle=f"{itr.source_department.code} → {itr.destination_department.code} · {itr.quantity_requested} u",
                badge=itr.status,
                target_route="/internal-transfers",
            )
        )

    return GlobalSearchResponse(query=q.strip(), total=len(results), results=results[:18])


@router.get("/notifications", response_model=NotificationsResponse)
def get_notifications(
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> NotificationsResponse:
    """Generate real-time clinical supply alerts for the Notification Centre from SQLite records."""
    hosp = session.active_hospital
    today = date.today()
    now = datetime.now(timezone.utc)
    items: list[NotificationItem] = []

    crit_query = (
        db.query(InventoryBatch)
        .options(joinedload(InventoryBatch.medicine), joinedload(InventoryBatch.department))
        .filter(
            InventoryBatch.hospital_id == hosp.id,
            InventoryBatch.status.in_(["CRITICAL_LOW", "EXPIRED", "EXPIRING_SOON"]),
        )
    )
    if session.assigned_department is not None:
        crit_query = crit_query.filter(InventoryBatch.department_id == session.assigned_department.id)
    crit_batches = crit_query.order_by(InventoryBatch.expiry_date.asc()).limit(8).all()
    for b in crit_batches:
        days_left = (b.expiry_date - today).days
        if b.status == "EXPIRED":
            items.append(
                NotificationItem(
                    id=f"notif-exp-{b.id}",
                    severity="CRITICAL",
                    category="Expiry Risk",
                    title=f"Expired lot {b.batch_number}",
                    message=f"{b.medicine.name} in {b.department.code} expired {abs(days_left)}d ago ({b.quantity_on_hand} units).",
                    timestamp=now - timedelta(minutes=25),
                    target_route="/expiry-rescue",
                )
            )
        elif b.status == "CRITICAL_LOW":
            items.append(
                NotificationItem(
                    id=f"notif-low-{b.id}",
                    severity="CRITICAL",
                    category="Shortage Alert",
                    title=f"Critical low stock in {b.department.code}",
                    message=f"{b.medicine.name} down to {b.quantity_on_hand} units (threshold {b.reorder_threshold}).",
                    timestamp=now - timedelta(hours=1),
                    target_route="/forecasts",
                )
            )
        else:
            items.append(
                NotificationItem(
                    id=f"notif-soon-{b.id}",
                    severity="WARNING",
                    category="Expiry Rescue",
                    title=f"Batch expiring in {days_left} days",
                    message=f"{b.medicine.name} ({b.batch_number}) in {b.department.code} has {b.quantity_on_hand} units at risk.",
                    timestamp=now - timedelta(hours=2),
                    target_route="/expiry-rescue",
                )
            )

    if "orders:read" in session.permissions:
        delayed_pos = (
            db.query(PurchaseOrder)
            .options(joinedload(PurchaseOrder.medicine), joinedload(PurchaseOrder.supplier))
            .filter(
                PurchaseOrder.hospital_id == hosp.id,
                PurchaseOrder.status == "DELAYED",
            )
            .limit(3)
            .all()
        )
        for po in delayed_pos:
            items.append(
                NotificationItem(
                    id=f"notif-po-{po.id}",
                    severity="WARNING",
                    category="Procurement",
                    title=f"Delayed shipment {po.po_number}",
                    message=f"{po.supplier.name} shipment for {po.medicine.name} ({po.quantity_ordered} units) is delayed.",
                    timestamp=po.ordered_at,
                    target_route="/procurement",
                )
            )

    if "transfers:read" in session.permissions:
        pending_trs = (
            db.query(TransferRequest)
            .options(
                joinedload(TransferRequest.medicine),
                joinedload(TransferRequest.source_hospital),
                joinedload(TransferRequest.destination_hospital),
            )
            .filter(
                or_(
                    TransferRequest.source_hospital_id == hosp.id,
                    TransferRequest.destination_hospital_id == hosp.id,
                ),
                TransferRequest.status.in_(["REQUESTED", "PENDING_APPROVAL"]),
            )
            .limit(4)
            .all()
        )
        for tr in pending_trs:
            peer = (
                tr.source_hospital.code
                if tr.destination_hospital_id == hosp.id
                else tr.destination_hospital.code
            )
            items.append(
                NotificationItem(
                    id=f"notif-tr-{tr.id}",
                    severity="INFO",
                    category="Transfer Request",
                    title=f"Pending approval: {tr.transfer_code}",
                    message=f"{tr.quantity_requested} units of {tr.medicine.name} with {peer} ({tr.distance_km} km).",
                    timestamp=tr.requested_at,
                    target_route="/transfers",
                )
            )

        rejected_trs = (
            db.query(TransferRequest)
            .options(joinedload(TransferRequest.medicine), joinedload(TransferRequest.source_hospital))
            .filter(
                TransferRequest.destination_hospital_id == hosp.id,
                TransferRequest.status == "REJECTED",
            )
            .order_by(TransferRequest.updated_at.desc())
            .limit(2)
            .all()
        )
        for rtr in rejected_trs:
            items.append(
                NotificationItem(
                    id=f"notif-rej-{rtr.id}",
                    severity="WARNING",
                    category="Rejected Transfer",
                    title=f"Transfer rejected: {rtr.transfer_code}",
                    message=f"{rtr.source_hospital.code} rejected {rtr.quantity_requested} u of {rtr.medicine.name}. Rematch available.",
                    timestamp=rtr.updated_at,
                    target_route="/transfers",
                )
            )

    if "orders:read" in session.permissions:
        draft_pos = (
            db.query(PurchaseOrder)
            .options(joinedload(PurchaseOrder.medicine))
            .filter(
                PurchaseOrder.hospital_id == hosp.id,
                PurchaseOrder.status == "DRAFT",
            )
            .limit(2)
            .all()
        )
        for dpo in draft_pos:
            items.append(
                NotificationItem(
                    id=f"notif-draftpo-{dpo.id}",
                    severity="WARNING",
                    category="Urgent Procurement",
                    title=f"Draft PO awaiting approval: {dpo.po_number}",
                    message=f"{dpo.quantity_ordered} u of {dpo.medicine.name} (${dpo.total_cost_usd:,.0f}) — approve to commit supply.",
                    timestamp=dpo.ordered_at,
                    target_route="/procurement",
                )
            )

    sev_rank = {"CRITICAL": 0, "WARNING": 1, "INFO": 2}
    items.sort(key=lambda i: sev_rank.get(i.severity, 9))

    return NotificationsResponse(
        hospital_code=hosp.code,
        unread_count=len(items),
        items=items[:15],
    )
