"""
VitalMesh AI — Genuine Predictive Stockout Intelligence Engine (Pure Python).

All calculations are deterministic mathematical/statistical models (zero randomness, zero LLM math):
- Calendar-complete series construction with missing-day tracking & imputation
- 7-day and 30-day simple moving averages
- Damped Holt-style Exponentially Weighted Moving Average (EWMA) with weekday seasonality
- OLS linear trend detection & robust sudden-spike detection
- Demand variability estimation (standard deviation & coefficient of variation)
- Statistical safety stock: ceil(Z * sqrt(L * sigma_d^2 + mu_d^2 * sigma_L^2))
- Day-by-day FEFO usable inventory depletion simulation accounting for expiry & confirmed incoming stock
- Transparent 0–100 shortage urgency scoring & walk-forward historical backtesting (MAE, RMSE, MAPE, WAPE, Bias)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, median

CRITICALITY_Z_SCORE: dict[str, float] = {
    "CRITICAL": 2.33,  # 99.0% cycle service level
    "HIGH": 1.96,      # 97.5% cycle service level
    "MEDIUM": 1.65,    # 95.0% cycle service level
    "STANDARD": 1.28,  # 90.0% cycle service level
}

CRITICALITY_URGENCY_WEIGHT: dict[str, float] = {
    "CRITICAL": 15.0,
    "HIGH": 11.0,
    "MEDIUM": 6.0,
    "STANDARD": 2.0,
}


@dataclass(frozen=True)
class FefoLot:
    expiry_date: date
    quantity: float


@dataclass(frozen=True)
class ScheduledDelivery:
    delivery_date: date
    quantity: float
    shelf_life_days: int
    source_label: str


@dataclass(frozen=True)
class DailySeriesDiagnostics:
    dates: list[date]
    raw_values: list[float | None]
    clean_values: list[float]
    observed_days: int
    missing_days_30d: int
    zero_consumption: bool
    insufficient_history: bool


@dataclass(frozen=True)
class BacktestPoint:
    record_date: date
    actual: float
    predicted: float


@dataclass(frozen=True)
class BacktestMetrics:
    test_days: int
    mae: float
    rmse: float
    mape_pct: float | None
    wape_pct: float | None
    bias: float
    points: list[BacktestPoint]


@dataclass(frozen=True)
class DepletionDayPoint:
    forecast_date: date
    day_index: int
    predicted_demand: float
    incoming_units: float
    expiring_units: float
    projected_usable_stock: float
    cumulative_shortfall: float


@dataclass(frozen=True)
class ForecastAnalysisResult:
    # Demand averages & EWMA
    ma_7: float
    ma_30: float
    ewma_daily: float
    forecast_daily_avg: float
    projected_horizon_demand: float

    # Trend & variability
    trend_direction: str
    trend_slope_weekly_pct: float
    demand_std_30d: float
    coefficient_of_variation: float
    spike_detected: bool
    spike_magnitude_pct: float

    # Safety stock & lead time
    supplier_lead_time_days: float
    lead_time_std_days: float
    calculated_safety_stock: int
    reorder_point: int

    # Inventory depletion & dates
    current_usable_stock: int
    confirmed_incoming_units: int
    expiring_within_horizon_units: int
    projected_ending_stock: int
    days_of_usable_supply: float | None
    predicted_stockout_date: date | None
    stockout_within_horizon: bool

    # Scoring & confidence
    urgency_score: int
    risk_level: str
    confidence_level: str
    confidence_score: int
    recommended_action: str
    recommended_order_qty: int

    # Diagnostics, backtest & trajectories
    observed_days: int
    missing_days_30d: int
    zero_consumption: bool
    insufficient_history: bool
    backtest: BacktestMetrics
    depletion_curve: list[DepletionDayPoint]
    historical_dates: list[date]
    historical_actuals: list[float]


def build_daily_series(
    records: dict[date, int | float],
    today: date,
    lookback_days: int = 90,
) -> DailySeriesDiagnostics:
    """
    Construct a calendar-aligned daily series over [today - (lookback_days - 1) .. today].
    Distinguishes true observed zeros from missing records; imputes internal gaps conservatively
    so missing logging days do not collapse moving averages while penalizing confidence.
    """
    start_date = today - timedelta(days=lookback_days - 1)
    dates = [start_date + timedelta(days=i) for i in range(lookback_days)]

    # Filter records inside lookback window
    in_window = {d: max(0.0, float(v)) for d, v in records.items() if start_date <= d <= today}
    observed_dates = sorted(in_window.keys())
    observed_days = len(observed_dates)

    if observed_days == 0:
        return DailySeriesDiagnostics(
            dates=dates,
            raw_values=[None] * lookback_days,
            clean_values=[0.0] * lookback_days,
            observed_days=0,
            missing_days_30d=30,
            zero_consumption=True,
            insufficient_history=True,
        )

    first_obs = observed_dates[0]
    observed_vals = [in_window[d] for d in observed_dates]
    zero_consumption = all(v == 0.0 for v in observed_vals)
    insufficient_history = observed_days < 7

    # Fallback baseline value for missing days inside the active observation span
    fallback_fill = float(median(observed_vals)) if observed_vals else 0.0

    raw_values: list[float | None] = []
    clean_values: list[float] = []
    missing_30d = 0
    cutoff_30d = today - timedelta(days=29)

    for d in dates:
        if d in in_window:
            val = in_window[d]
            raw_values.append(val)
            clean_values.append(val)
        else:
            raw_values.append(None)
            if d >= cutoff_30d:
                missing_30d += 1
            if d < first_obs:
                clean_values.append(0.0)
            else:
                # Impute gap using local observed mean of last up to 7 available points
                prior_observed = [v for v in raw_values[-8:-1] if v is not None]
                clean_values.append(mean(prior_observed) if prior_observed else fallback_fill)

    return DailySeriesDiagnostics(
        dates=dates,
        raw_values=raw_values,
        clean_values=clean_values,
        observed_days=observed_days,
        missing_days_30d=missing_30d,
        zero_consumption=zero_consumption,
        insufficient_history=insufficient_history,
    )


def _compute_weekday_factors(
    dates: list[date],
    values: list[float],
    observed_days: int,
) -> tuple[float, float]:
    """Compute bounded weekday/weekend seasonality multipliers when >=21 days exist."""
    if observed_days < 21:
        return 1.0, 1.0

    weekday_vals = [v for d, v in zip(dates, values) if d.weekday() < 5]
    weekend_vals = [v for d, v in zip(dates, values) if d.weekday() >= 5]
    overall = mean(values) if values else 0.0
    if overall <= 0.0 or not weekday_vals or not weekend_vals:
        return 1.0, 1.0

    wd_factor = max(0.80, min(1.20, mean(weekday_vals) / overall))
    we_factor = max(0.75, min(1.20, mean(weekend_vals) / overall))
    return wd_factor, we_factor


def _fit_holt_damped_ewma(
    values: list[float],
    alpha: float = 0.25,
    beta: float = 0.15,
    phi: float = 0.85,
) -> tuple[float, float]:
    """
    Fit a damped Holt exponentially weighted level + trend model deterministically.
    Returns (level, damped_trend).
    """
    if not values:
        return 0.0, 0.0
    if len(values) == 1:
        return max(0.0, values[0]), 0.0

    init_window = values[: min(7, len(values))]
    level = mean(init_window)
    trend = (values[min(6, len(values) - 1)] - values[0]) / max(1, min(6, len(values) - 1))

    for y in values[1:]:
        prev_level = level
        prev_trend = trend
        level = alpha * y + (1.0 - alpha) * (prev_level + phi * prev_trend)
        trend = beta * (level - prev_level) + (1.0 - beta) * phi * prev_trend

    # Clamp extreme trend distortion so single outliers cannot explode 30-day forecasts
    max_trend = max(0.5, level * 0.12)
    trend = max(-max_trend, min(max_trend, trend))
    return max(0.0, level), trend


def _predict_horizon_from_holt(
    level: float,
    trend: float,
    start_date: date,
    horizon_days: int,
    wd_factor: float,
    we_factor: float,
    phi: float = 0.85,
) -> list[float]:
    """Generate deterministic h-step daily demand forecasts for h = 1..horizon_days."""
    preds: list[float] = []
    phi_sum = 0.0
    for h in range(1, horizon_days + 1):
        phi_sum += phi**h
        base = max(0.0, level + phi_sum * trend)
        target_day = start_date + timedelta(days=h)
        season = we_factor if target_day.weekday() >= 5 else wd_factor
        preds.append(round(max(0.0, base * season), 3))
    return preds


def _sample_std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    avg = mean(values)
    variance = sum((v - avg) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(max(0.0, variance))


def _ols_daily_slope(values: list[float]) -> float:
    """Compute ordinary least-squares slope per day over the supplied window."""
    n = len(values)
    if n < 3:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = mean(values)
    num = sum((i - x_mean) * (y - y_mean) for i, y in enumerate(values))
    den = sum((i - x_mean) ** 2 for i in range(n))
    return num / den if den > 0 else 0.0


def backtest_demand_series(
    dates: list[date],
    raw_values: list[float | None],
    clean_values: list[float],
    observed_days: int,
    holdout_days: int = 14,
) -> BacktestMetrics:
    """
    Perform strict walk-forward (rolling-origin) backtesting over the last `holdout_days`
    using only strictly prior history for each prediction (zero lookahead bias).
    """
    n = len(clean_values)
    # Use only observed span
    first_obs_idx = next((i for i, v in enumerate(raw_values) if v is not None), n)
    active_len = n - first_obs_idx
    if observed_days < 10 or active_len < 10:
        return BacktestMetrics(
            test_days=0,
            mae=0.0,
            rmse=0.0,
            mape_pct=None,
            wape_pct=None,
            bias=0.0,
            points=[],
        )

    eff_holdout = min(holdout_days, max(4, active_len // 3))
    start_idx = n - eff_holdout

    points: list[BacktestPoint] = []
    abs_errors: list[float] = []
    sq_errors: list[float] = []
    signed_errors: list[float] = []
    ape_values: list[float] = []
    sum_actual = 0.0

    for idx in range(start_idx, n):
        actual = raw_values[idx]
        if actual is None:
            continue
        hist_dates = dates[first_obs_idx:idx]
        hist_vals = clean_values[first_obs_idx:idx]
        if len(hist_vals) < 5:
            continue

        wd_f, we_f = _compute_weekday_factors(hist_dates, hist_vals, len(hist_vals))
        level, trend = _fit_holt_damped_ewma(hist_vals)
        pred = _predict_horizon_from_holt(
            level, trend, hist_dates[-1], 1, wd_f, we_f
        )[0]

        err = pred - actual
        abs_err = abs(err)
        abs_errors.append(abs_err)
        sq_errors.append(err**2)
        signed_errors.append(err)
        sum_actual += actual
        if actual > 0:
            ape_values.append((abs_err / actual) * 100.0)

        points.append(
            BacktestPoint(
                record_date=dates[idx],
                actual=round(actual, 2),
                predicted=round(pred, 2),
            )
        )

    if not points:
        return BacktestMetrics(
            test_days=0,
            mae=0.0,
            rmse=0.0,
            mape_pct=None,
            wape_pct=None,
            bias=0.0,
            points=[],
        )

    mae = round(mean(abs_errors), 2)
    rmse = round(math.sqrt(mean(sq_errors)), 2)
    bias = round(mean(signed_errors), 2)
    mape_pct = round(mean(ape_values), 1) if ape_values else None
    wape_pct = round((sum(abs_errors) / sum_actual) * 100.0, 1) if sum_actual > 0 else 0.0

    return BacktestMetrics(
        test_days=len(points),
        mae=mae,
        rmse=rmse,
        mape_pct=mape_pct,
        wape_pct=wape_pct,
        bias=bias,
        points=points,
    )


def project_usable_inventory_depletion(
    *,
    initial_lots: list[FefoLot],
    scheduled_deliveries: list[ScheduledDelivery],
    daily_forecasts: list[float],
    today: date,
) -> tuple[list[DepletionDayPoint], date | None, int]:
    """
    Simulate day-by-day FEFO usable inventory over len(daily_forecasts) days:
    1. Add any confirmed incoming stock arriving on day d as fresh FEFO lot.
    2. Write off any lots with expiry_date <= day d (cannot be dispensed).
    3. Deduct day d predicted demand from earliest-expiring usable lots first (FEFO).
    Returns (curve, first_stockout_date_in_horizon, total_expired_units_in_horizon).
    """
    # Keep only currently non-expired positive lots
    lots: list[list] = sorted(
        [[lot.expiry_date, float(lot.quantity)] for lot in initial_lots if lot.quantity > 0 and lot.expiry_date > today],
        key=lambda item: item[0],
    )

    deliveries_by_day: dict[date, list[ScheduledDelivery]] = {}
    for d in scheduled_deliveries:
        if d.quantity > 0:
            eff_date = d.delivery_date if d.delivery_date > today else today + timedelta(days=1)
            deliveries_by_day.setdefault(eff_date, []).append(d)

    curve: list[DepletionDayPoint] = []
    stockout_date: date | None = None
    total_expired_units = 0.0
    cum_shortfall = 0.0

    for h, demand in enumerate(daily_forecasts, start=1):
        sim_date = today + timedelta(days=h)

        # 1. Receive confirmed incoming deliveries scheduled for today
        incoming_today = 0.0
        for deliv in deliveries_by_day.get(sim_date, []):
            incoming_today += deliv.quantity
            lots.append([sim_date + timedelta(days=deliv.shelf_life_days), float(deliv.quantity)])
        if incoming_today > 0:
            lots.sort(key=lambda item: item[0])

        # 2. Remove lots expiring on or before sim_date
        expiring_today = 0.0
        usable_lots: list[list] = []
        for lot in lots:
            if lot[0] <= sim_date:
                expiring_today += lot[1]
            elif lot[1] > 0:
                usable_lots.append(lot)
        lots = usable_lots
        total_expired_units += expiring_today

        # 3. Deduct predicted demand strictly via FEFO
        remaining_demand = max(0.0, float(demand))
        for lot in lots:
            if remaining_demand <= 0:
                break
            take = min(lot[1], remaining_demand)
            lot[1] -= take
            remaining_demand -= take

        if remaining_demand > 1e-6:
            cum_shortfall += remaining_demand

        usable_end = sum(lot[1] for lot in lots)
        if stockout_date is None and demand > 0 and (usable_end <= 1e-6 or remaining_demand > 1e-6):
            stockout_date = sim_date

        curve.append(
            DepletionDayPoint(
                forecast_date=sim_date,
                day_index=h,
                predicted_demand=round(demand, 2),
                incoming_units=round(incoming_today, 2),
                expiring_units=round(expiring_today, 2),
                projected_usable_stock=round(usable_end, 2),
                cumulative_shortfall=round(cum_shortfall, 2),
            )
        )

    return curve, stockout_date, round(total_expired_units)


def run_medicine_forecast(
    *,
    consumption_by_date: dict[date, int | float],
    fefo_lots: list[FefoLot],
    scheduled_deliveries: list[ScheduledDelivery],
    criticality: str,
    supplier_lead_time_days: float,
    lead_time_std_days: float,
    configured_safety_stock: int,
    today: date | None = None,
    horizon_days: int = 30,
) -> ForecastAnalysisResult:
    """
    Execute the complete deterministic stockout intelligence pipeline for one medicine
    (either hospital-wide or scoped to a single department).
    """
    ref_today = today or date.today()
    horizon = max(7, min(30, horizon_days))

    diag = build_daily_series(consumption_by_date, ref_today, lookback_days=90)
    first_obs_idx = next((i for i, v in enumerate(diag.raw_values) if v is not None), len(diag.clean_values))
    active_dates = diag.dates[first_obs_idx:]
    active_values = diag.clean_values[first_obs_idx:]

    # Current non-expired usable stock
    current_usable = round(
        sum(lot.quantity for lot in fefo_lots if lot.quantity > 0 and lot.expiry_date > ref_today)
    )
    confirmed_incoming_in_horizon = round(
        sum(
            d.quantity
            for d in scheduled_deliveries
            if d.quantity > 0 and d.delivery_date <= ref_today + timedelta(days=horizon)
        )
    )

    # Moving averages & variability on active series
    if diag.zero_consumption or not active_values:
        ma_7 = 0.0
        ma_30 = 0.0
        ewma_daily = 0.0
        demand_std_30d = 0.0
        cv = 0.0
        trend_direction = "STABLE"
        trend_slope_weekly_pct = 0.0
        spike_detected = False
        spike_magnitude_pct = 0.0
        daily_forecasts = [0.0] * horizon
        backtest = BacktestMetrics(0, 0.0, 0.0, None, None, 0.0, [])
    else:
        win_7 = active_values[-min(7, len(active_values)) :]
        win_30 = active_values[-min(30, len(active_values)) :]
        ma_7 = round(mean(win_7), 2)
        ma_30 = round(mean(win_30), 2)
        demand_std_30d = round(_sample_std(win_30), 2)
        cv = round(demand_std_30d / ma_30, 3) if ma_30 > 0 else 0.0

        # Sudden demand spike detection (compare last 3 days vs prior 27-day baseline)
        spike_detected = False
        spike_magnitude_pct = 0.0
        if len(win_30) >= 10:
            baseline = win_30[:-3]
            recent_3 = win_30[-3:]
            base_mean = mean(baseline)
            base_std = _sample_std(baseline)
            recent_mean = mean(recent_3)
            if base_mean > 0:
                pct_jump = ((recent_mean - base_mean) / base_mean) * 100.0
                z_jump = (recent_mean - base_mean) / max(base_std, 0.5)
                max_day_z = (max(recent_3) - base_mean) / max(base_std, 0.5)
                if (z_jump >= 2.0 and pct_jump >= 35.0) or (max_day_z >= 3.0 and pct_jump >= 25.0):
                    spike_detected = True
                    spike_magnitude_pct = round(pct_jump, 1)

        # Trend detection via OLS slope over last 30 days
        daily_slope = _ols_daily_slope(win_30)
        trend_slope_weekly_pct = round(((daily_slope * 7.0) / ma_30) * 100.0, 1) if ma_30 > 0 else 0.0
        if spike_detected:
            trend_direction = "SPIKE"
        elif trend_slope_weekly_pct >= 5.0:
            trend_direction = "RISING"
        elif trend_slope_weekly_pct <= -5.0:
            trend_direction = "FALLING"
        else:
            trend_direction = "STABLE"

        # Damped Holt-EWMA + weekday seasonality forecast
        if diag.insufficient_history:
            ewma_daily = round(mean(active_values), 2)
            daily_forecasts = [ewma_daily] * horizon
        else:
            wd_f, we_f = _compute_weekday_factors(active_dates, active_values, diag.observed_days)
            level, trend = _fit_holt_damped_ewma(active_values)
            ewma_daily = round(level, 2)
            daily_forecasts = _predict_horizon_from_holt(
                level, trend, ref_today, horizon, wd_f, we_f
            )

        backtest = backtest_demand_series(
            diag.dates, diag.raw_values, diag.clean_values, diag.observed_days, holdout_days=14
        )

    forecast_daily_avg = round(mean(daily_forecasts), 2) if daily_forecasts else 0.0
    projected_horizon_demand = round(sum(daily_forecasts), 1)

    # Statistical safety stock & reorder point
    z_score = CRITICALITY_Z_SCORE.get(criticality.upper(), 1.65)
    eff_lead = max(1.0, float(supplier_lead_time_days))
    eff_lead_std = max(0.25, float(lead_time_std_days))
    if forecast_daily_avg <= 0:
        calc_safety = 0
        reorder_point = 0
    else:
        combined_std = math.sqrt(
            (eff_lead * (demand_std_30d**2)) + ((forecast_daily_avg**2) * (eff_lead_std**2))
        )
        calc_safety = max(1, math.ceil(z_score * combined_std))
        reorder_point = math.ceil((forecast_daily_avg * eff_lead) + calc_safety)

    effective_safety = max(calc_safety, configured_safety_stock)

    # Simulate day-by-day usable inventory depletion (FEFO + expiry + confirmed incoming)
    curve, stockout_date_in_horizon, expired_in_horizon = project_usable_inventory_depletion(
        initial_lots=fefo_lots,
        scheduled_deliveries=scheduled_deliveries,
        daily_forecasts=daily_forecasts,
        today=ref_today,
    )

    ending_stock = round(curve[-1].projected_usable_stock) if curve else current_usable
    stockout_within_horizon = stockout_date_in_horizon is not None

    if stockout_date_in_horizon is not None:
        days_of_supply: float | None = float((stockout_date_in_horizon - ref_today).days)
        predicted_stockout_date: date | None = stockout_date_in_horizon
    elif forecast_daily_avg > 0:
        extra_days = ending_stock / forecast_daily_avg
        total_days = round(horizon + extra_days, 1)
        days_of_supply = total_days
        predicted_stockout_date = ref_today + timedelta(days=int(min(total_days, 3650)))
    else:
        days_of_supply = None
        predicted_stockout_date = None

    # Shortage Urgency Score (0–100)
    if diag.zero_consumption:
        urgency_raw = 0.0 if current_usable > 0 else (25.0 if configured_safety_stock > 0 else 0.0)
    else:
        # 1. Runway vs supplier lead time (0–45 pts)
        if days_of_supply is None:
            runway_pts = 0.0
        elif days_of_supply <= eff_lead:
            runway_pts = 45.0
        elif days_of_supply <= eff_lead * 1.5:
            runway_pts = 39.0
        elif days_of_supply <= 14.0:
            runway_pts = 26.0 + (14.0 - days_of_supply) * 1.1
        elif days_of_supply <= 30.0:
            runway_pts = 10.0 + ((30.0 - days_of_supply) / 16.0) * 15.0
        elif days_of_supply <= 45.0:
            runway_pts = ((45.0 - days_of_supply) / 15.0) * 8.0
        else:
            runway_pts = 0.0

        # 2. Reorder point & safety stock deficit (0–25 pts)
        target_buffer = math.ceil(forecast_daily_avg * eff_lead) + effective_safety
        if target_buffer > 0:
            net_position = current_usable + confirmed_incoming_in_horizon - expired_in_horizon
            deficit_ratio = max(0.0, (target_buffer - net_position) / target_buffer)
            safety_pts = min(25.0, deficit_ratio * 25.0)
        else:
            safety_pts = 0.0

        # 3. Criticality weight (0–15 pts, scaled by actual risk exposure so healthy stock stays low)
        crit_base = CRITICALITY_URGENCY_WEIGHT.get(criticality.upper(), 5.0)
        exposure_mult = 1.0 if (days_of_supply is not None and days_of_supply <= 21.0) else (
            0.5 if (days_of_supply is not None and days_of_supply <= 35.0) else 0.15
        )
        crit_pts = crit_base * exposure_mult

        # 4. Trend/Spike & Expiry erosion (0–15 pts)
        trend_pts = 8.0 if spike_detected else (5.0 if trend_direction == "RISING" else 0.0)
        expiry_ratio = (expired_in_horizon / max(current_usable, 1)) if current_usable > 0 else 0.0
        expiry_pts = min(7.0, expiry_ratio * 14.0)

        urgency_raw = runway_pts + safety_pts + crit_pts + trend_pts + expiry_pts

    urgency_score = max(0, min(100, round(urgency_raw)))

    if urgency_score >= 70:
        risk_level = "CRITICAL"
    elif urgency_score >= 45:
        risk_level = "HIGH"
    elif urgency_score >= 22:
        risk_level = "WATCH"
    else:
        risk_level = "STABLE"

    # Forecast Confidence Score (0–100) & Level
    if diag.insufficient_history:
        conf_score = max(15, round(20 + (diag.observed_days / 7.0) * 25))
    elif diag.zero_consumption:
        conf_score = 45
    else:
        completeness_score = max(0.0, 1.0 - (diag.missing_days_30d / 30.0)) * 35.0
        if backtest.wape_pct is not None:
            accuracy_score = max(0.0, (1.0 - min(backtest.wape_pct, 60.0) / 60.0)) * 45.0
        else:
            accuracy_score = 22.0
        stability_score = max(0.0, (1.0 - min(cv, 1.0))) * 20.0
        spike_penalty = 10.0 if spike_detected else 0.0
        conf_score = max(15, min(98, round(completeness_score + accuracy_score + stability_score - spike_penalty)))

    confidence_level = "HIGH" if conf_score >= 75 else ("MEDIUM" if conf_score >= 48 else "LOW")

    # Recommended Order Quantity & Operational Action
    target_cover_units = math.ceil((forecast_daily_avg * (eff_lead + 21.0)) + effective_safety)
    projected_net = current_usable + confirmed_incoming_in_horizon - expired_in_horizon
    rec_order_qty = max(0, target_cover_units - projected_net) if forecast_daily_avg > 0 else 0

    if diag.observed_days == 0:
        rec_action = "No consumption history recorded — record daily usage to generate a forecast"
    elif diag.zero_consumption:
        rec_action = "Zero recorded usage over observed days — verify department utilization"
    elif diag.insufficient_history:
        rec_action = (
            f"Limited history ({diag.observed_days} day(s)) — record more usage for reliable forecast"
            if rec_order_qty == 0
            else f"Limited history ({diag.observed_days}d); monitor stock (+{rec_order_qty} units estimated)"
        )
    elif stockout_date_in_horizon is not None and (days_of_supply or 0) <= eff_lead:
        rec_action = (
            f"Emergency inter-hospital transfer + expedited PO (+{rec_order_qty} units)"
            if rec_order_qty > 0
            else "Initiate emergency inter-hospital transfer immediately"
        )
    elif expired_in_horizon > 0 and stockout_within_horizon:
        rec_action = f"Redistribute {expired_in_horizon} expiring units & order fresh lot (+{rec_order_qty})"
    elif risk_level in {"CRITICAL", "HIGH"}:
        if confirmed_incoming_in_horizon > 0 and rec_order_qty == 0:
            rec_action = f"Expedite {confirmed_incoming_in_horizon} confirmed incoming units"
        else:
            rec_action = f"Place replenishment order (+{rec_order_qty} units before {eff_lead:.0f}d lead window)"
    elif spike_detected:
        rec_action = f"Monitor +{spike_magnitude_pct:.0f}% demand spike & verify department stock"
    elif risk_level == "WATCH":
        rec_action = f"Schedule routine reorder (+{rec_order_qty} units)" if rec_order_qty > 0 else "Monitor consumption velocity"
    else:
        rec_action = "Stock healthy — maintain routine FEFO monitoring"

    # Last 30 days of historical dates/actuals for chart plotting
    hist_30_dates = diag.dates[-30:]
    hist_30_actuals = [round(v, 2) for v in diag.clean_values[-30:]]

    return ForecastAnalysisResult(
        ma_7=ma_7,
        ma_30=ma_30,
        ewma_daily=ewma_daily,
        forecast_daily_avg=forecast_daily_avg,
        projected_horizon_demand=projected_horizon_demand,
        trend_direction=trend_direction,
        trend_slope_weekly_pct=trend_slope_weekly_pct,
        demand_std_30d=demand_std_30d,
        coefficient_of_variation=cv,
        spike_detected=spike_detected,
        spike_magnitude_pct=spike_magnitude_pct,
        supplier_lead_time_days=round(eff_lead, 1),
        lead_time_std_days=round(eff_lead_std, 2),
        calculated_safety_stock=calc_safety,
        reorder_point=reorder_point,
        current_usable_stock=current_usable,
        confirmed_incoming_units=confirmed_incoming_in_horizon,
        expiring_within_horizon_units=expired_in_horizon,
        projected_ending_stock=ending_stock,
        days_of_usable_supply=days_of_supply,
        predicted_stockout_date=predicted_stockout_date,
        stockout_within_horizon=stockout_within_horizon,
        urgency_score=urgency_score,
        risk_level=risk_level,
        confidence_level=confidence_level,
        confidence_score=conf_score,
        recommended_action=rec_action,
        recommended_order_qty=rec_order_qty,
        observed_days=diag.observed_days,
        missing_days_30d=diag.missing_days_30d,
        zero_consumption=diag.zero_consumption,
        insufficient_history=diag.insufficient_history,
        backtest=backtest,
        depletion_curve=curve,
        historical_dates=hist_30_dates,
        historical_actuals=hist_30_actuals,
    )
