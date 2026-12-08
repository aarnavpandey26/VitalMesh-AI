"""Unit and API integration tests for the VitalMesh AI Predictive Stockout Intelligence Engine."""

import math
import unittest
from datetime import date, timedelta

from fastapi.testclient import TestClient

from app.main import app
from app.services.forecasting import (
    FefoLot,
    ScheduledDelivery,
    build_daily_series,
    run_medicine_forecast,
)


class TestForecastingEdgeCases(unittest.TestCase):
    def setUp(self) -> None:
        self.today = date(2026, 12, 7)

    def test_zero_consumption_with_stock_no_divide_by_zero(self) -> None:
        records = {self.today - timedelta(days=i): 0 for i in range(45)}
        res = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(expiry_date=self.today + timedelta(days=180), quantity=100)],
            scheduled_deliveries=[],
            criticality="CRITICAL",
            supplier_lead_time_days=3.0,
            lead_time_std_days=0.5,
            configured_safety_stock=20,
            today=self.today,
            horizon_days=30,
        )
        self.assertTrue(res.zero_consumption)
        self.assertEqual(res.ma_7, 0.0)
        self.assertEqual(res.ma_30, 0.0)
        self.assertEqual(res.ewma_daily, 0.0)
        self.assertEqual(res.forecast_daily_avg, 0.0)
        self.assertIsNone(res.predicted_stockout_date)
        self.assertIsNone(res.days_of_usable_supply)
        self.assertFalse(res.stockout_within_horizon)
        self.assertEqual(res.urgency_score, 0)

    def test_missing_records_imputed_and_penalizes_confidence(self) -> None:
        # Complete 45-day steady series at 20/day
        complete = {self.today - timedelta(days=i): 20 for i in range(45)}
        # Same series but missing 12 days inside the last 30 days
        sparse = {
            d: v
            for d, v in complete.items()
            if (self.today - d).days % 3 != 1
        }
        diag = build_daily_series(sparse, self.today, lookback_days=90)
        self.assertGreaterEqual(diag.missing_days_30d, 9)

        res_full = run_medicine_forecast(
            consumption_by_date=complete,
            fefo_lots=[FefoLot(self.today + timedelta(days=180), 400)],
            scheduled_deliveries=[],
            criticality="HIGH",
            supplier_lead_time_days=3.0,
            lead_time_std_days=0.5,
            configured_safety_stock=60,
            today=self.today,
        )
        res_sparse = run_medicine_forecast(
            consumption_by_date=sparse,
            fefo_lots=[FefoLot(self.today + timedelta(days=180), 400)],
            scheduled_deliveries=[],
            criticality="HIGH",
            supplier_lead_time_days=3.0,
            lead_time_std_days=0.5,
            configured_safety_stock=60,
            today=self.today,
        )
        # Imputation prevents MA from falsely collapsing toward 0
        self.assertAlmostEqual(res_sparse.ma_30, 20.0, delta=0.5)
        self.assertAlmostEqual(res_sparse.ma_7, 20.0, delta=0.5)
        # Missing data lowers confidence score relative to complete series
        self.assertLess(res_sparse.confidence_score, res_full.confidence_score)

    def test_insufficient_history_empty_and_short(self) -> None:
        # 0 records
        res_empty = run_medicine_forecast(
            consumption_by_date={},
            fefo_lots=[FefoLot(self.today + timedelta(days=120), 50)],
            scheduled_deliveries=[],
            criticality="MEDIUM",
            supplier_lead_time_days=2.0,
            lead_time_std_days=0.5,
            configured_safety_stock=15,
            today=self.today,
        )
        self.assertTrue(res_empty.insufficient_history)
        self.assertEqual(res_empty.confidence_level, "LOW")
        self.assertEqual(res_empty.observed_days, 0)

        # 4 days of history
        short_records = {self.today - timedelta(days=i): 12 for i in range(4)}
        res_short = run_medicine_forecast(
            consumption_by_date=short_records,
            fefo_lots=[FefoLot(self.today + timedelta(days=120), 60)],
            scheduled_deliveries=[],
            criticality="MEDIUM",
            supplier_lead_time_days=2.0,
            lead_time_std_days=0.5,
            configured_safety_stock=15,
            today=self.today,
        )
        self.assertTrue(res_short.insufficient_history)
        self.assertEqual(res_short.confidence_level, "LOW")
        self.assertAlmostEqual(res_short.forecast_daily_avg, 12.0, delta=0.2)
        self.assertEqual(res_short.predicted_stockout_date, self.today + timedelta(days=5))

    def test_sudden_demand_spike_detected_and_damped(self) -> None:
        records = {}
        for i in range(45):
            d = self.today - timedelta(days=44 - i)
            # Steady baseline around 10/day for 42 days, then sudden spike to 32/day in last 3 days
            records[d] = 32 if i >= 42 else (10 + (i % 2))
        res = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(self.today + timedelta(days=180), 250)],
            scheduled_deliveries=[],
            criticality="CRITICAL",
            supplier_lead_time_days=3.0,
            lead_time_std_days=0.5,
            configured_safety_stock=50,
            today=self.today,
        )
        self.assertTrue(res.spike_detected)
        self.assertEqual(res.trend_direction, "SPIKE")
        self.assertGreater(res.spike_magnitude_pct, 100.0)
        # Damped EWMA responds above baseline (10) without wildly exploding above the peak (32)
        self.assertGreater(res.forecast_daily_avg, 12.0)
        self.assertLess(res.forecast_daily_avg, 40.0)

    def test_expiry_reduces_usable_inventory_and_triggers_stockout(self) -> None:
        # 10/day steady demand, 200 units on hand — normally 20 days of supply,
        # BUT the entire batch expires in 4 days!
        records = {self.today - timedelta(days=i): 10 for i in range(40)}
        res = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(expiry_date=self.today + timedelta(days=4), quantity=200)],
            scheduled_deliveries=[],
            criticality="HIGH",
            supplier_lead_time_days=3.0,
            lead_time_std_days=0.5,
            configured_safety_stock=30,
            today=self.today,
            horizon_days=30,
        )
        self.assertTrue(res.stockout_within_horizon)
        self.assertEqual(res.predicted_stockout_date, self.today + timedelta(days=4))
        self.assertEqual(res.expiring_within_horizon_units, 170)  # 30 consumed on days 1..3, 170 expire on day 4
        self.assertGreaterEqual(res.urgency_score, 70)

    def test_confirmed_incoming_stock_prevents_stockout(self) -> None:
        # 10/day demand, 50 units on hand -> would stock out on day 5
        # Confirmed delivery of 180 units arrives on day 4 -> prevents stockout across 14d horizon!
        records = {self.today - timedelta(days=i): 10 for i in range(40)}
        res_without = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(self.today + timedelta(days=180), 50)],
            scheduled_deliveries=[],
            criticality="HIGH",
            supplier_lead_time_days=3.0,
            lead_time_std_days=0.5,
            configured_safety_stock=30,
            today=self.today,
            horizon_days=14,
        )
        res_with = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(self.today + timedelta(days=180), 50)],
            scheduled_deliveries=[
                ScheduledDelivery(
                    delivery_date=self.today + timedelta(days=4),
                    quantity=180,
                    shelf_life_days=365,
                    source_label="PO-TEST-1",
                )
            ],
            criticality="HIGH",
            supplier_lead_time_days=3.0,
            lead_time_std_days=0.5,
            configured_safety_stock=30,
            today=self.today,
            horizon_days=14,
        )
        self.assertTrue(res_without.stockout_within_horizon)
        self.assertEqual(res_without.predicted_stockout_date, self.today + timedelta(days=5))
        self.assertFalse(res_with.stockout_within_horizon)
        self.assertEqual(res_with.confirmed_incoming_units, 180)
        self.assertGreater(res_with.projected_ending_stock, 70)
        self.assertLess(res_with.urgency_score, res_without.urgency_score)

    def test_safety_stock_formula_and_criticality_ordering(self) -> None:
        # Constant 20/day (sigma_d = 0), L = 4.0, sigma_L = 1.0 -> combined_std = 20.0
        records = {self.today - timedelta(days=i): 20 for i in range(40)}
        res_crit = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(self.today + timedelta(days=300), 1000)],
            scheduled_deliveries=[],
            criticality="CRITICAL",
            supplier_lead_time_days=4.0,
            lead_time_std_days=1.0,
            configured_safety_stock=0,
            today=self.today,
        )
        res_std = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(self.today + timedelta(days=300), 1000)],
            scheduled_deliveries=[],
            criticality="STANDARD",
            supplier_lead_time_days=4.0,
            lead_time_std_days=1.0,
            configured_safety_stock=0,
            today=self.today,
        )
        self.assertEqual(res_crit.calculated_safety_stock, math.ceil(2.33 * 20.0))
        self.assertEqual(res_std.calculated_safety_stock, math.ceil(1.28 * 20.0))
        self.assertGreater(res_crit.calculated_safety_stock, res_std.calculated_safety_stock)
        # Constant series backtest must be exact 0 error and 100% deterministic
        self.assertEqual(res_crit.backtest.mae, 0.0)
        self.assertEqual(res_crit.backtest.rmse, 0.0)
        self.assertEqual(res_crit.backtest.wape_pct, 0.0)

    def test_urgency_score_strictly_bounded_0_to_100(self) -> None:
        records = {self.today - timedelta(days=i): 50 for i in range(45)}
        extreme_shortage = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(self.today + timedelta(days=2), 10)],
            scheduled_deliveries=[],
            criticality="CRITICAL",
            supplier_lead_time_days=6.0,
            lead_time_std_days=1.5,
            configured_safety_stock=400,
            today=self.today,
        )
        extreme_surplus = run_medicine_forecast(
            consumption_by_date=records,
            fefo_lots=[FefoLot(self.today + timedelta(days=500), 10000)],
            scheduled_deliveries=[],
            criticality="STANDARD",
            supplier_lead_time_days=1.0,
            lead_time_std_days=0.25,
            configured_safety_stock=100,
            today=self.today,
        )
        self.assertGreaterEqual(extreme_shortage.urgency_score, 0)
        self.assertLessEqual(extreme_shortage.urgency_score, 100)
        self.assertGreaterEqual(extreme_shortage.urgency_score, 80)
        self.assertGreaterEqual(extreme_surplus.urgency_score, 0)
        self.assertLessEqual(extreme_surplus.urgency_score, 10)

    def test_api_hospital_department_and_horizon_endpoints(self) -> None:
        with TestClient(app) as client:
            accts = client.get("/api/v1/auth/demo-accounts").json()
            admin = next(a for a in accts if a["hospital"]["code"] == "HOSP-01" and a["role"] == "HOSPITAL_ADMIN")
            s = client.post("/api/v1/auth/switch", json={"user_id": admin["id"]}).json()
            headers = {"Authorization": f"Bearer {s['access_token']}"}

            # Hospital-wide 7, 14, and 30 day horizons
            for horizon in (7, 14, 30):
                res = client.get(
                    f"/api/v1/intelligence/forecasts?horizon_days={horizon}",
                    headers=headers,
                )
                self.assertEqual(res.status_code, 200, res.text)
                body = res.json()
                self.assertEqual(body["scope_type"], "HOSPITAL")
                self.assertEqual(body["horizon_days"], horizon)
                self.assertEqual(body["total_medicines_evaluated"], 30)
                self.assertGreater(body["portfolio_backtest"]["medicines_backtested"], 0)
                self.assertIsNotNone(body["portfolio_backtest"]["avg_wape_pct"])

            # Department-wise forecast
            hosp = client.get("/api/v1/hospitals/current", headers=headers).json()
            icu_id = next(d["id"] for d in hosp["departments"] if d["code"] == "ICU")
            dept_res = client.get(
                f"/api/v1/intelligence/forecasts?horizon_days=14&department_id={icu_id}",
                headers=headers,
            )
            self.assertEqual(dept_res.status_code, 200, dept_res.text)
            dept_body = dept_res.json()
            self.assertEqual(dept_body["scope_type"], "DEPARTMENT")
            self.assertEqual(dept_body["scope_department_name"], "ICU")
            self.assertGreater(len(dept_body["items"]), 0)

            # Single medicine chart detail endpoint
            med_id = dept_body["items"][0]["medicine_id"]
            det_res = client.get(
                f"/api/v1/intelligence/forecasts/{med_id}?horizon_days=30&department_id={icu_id}",
                headers=headers,
            )
            self.assertEqual(det_res.status_code, 200, det_res.text)
            det = det_res.json()
            self.assertEqual(len(det["depletion_chart"]), 30)
            self.assertEqual(len(det["consumption_chart"]), 60)  # 30 historical + 30 forecast


if __name__ == "__main__":
    unittest.main(verbosity=2)
