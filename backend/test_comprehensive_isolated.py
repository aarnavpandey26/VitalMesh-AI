"""
Isolated-Database Comprehensive Unit & Integration Test Suite.
Uses a dedicated temporary SQLite database via FastAPI dependency override so it
never reads or mutates `backend/data/vitalmesh.db`.
"""

from __future__ import annotations

from datetime import date, timedelta
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.core.rate_limit import reset_rate_limits
from app.main import app
from app.models import Department, Hospital, InventoryBatch, Medicine, PurchaseOrder, Supplier
from app.services.forecasting import FefoLot, ScheduledDelivery, run_medicine_forecast
from app.services.seed import seed_database


class IsolatedVitalMeshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(cls._tmpdir.name, "isolated_test.db")
        cls.engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
            future=True,
        )

        @event.listens_for(cls.engine, "connect")
        def _pragmas(dbapi_conn, _rec):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA busy_timeout=5000;")
            cur.close()

        Base.metadata.create_all(bind=cls.engine)
        cls.TestSession = sessionmaker(
            bind=cls.engine, autoflush=False, autocommit=False, expire_on_commit=False
        )
        with cls.TestSession() as db:
            seed_database(db, force=True)

        def _override_get_db():
            db = cls.TestSession()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = _override_get_db
        cls.client = TestClient(app)

        reset_rate_limits()
        accts = cls.client.get("/api/v1/auth/demo-accounts").json()
        cls.h1_admin = next(a for a in accts if a["role"] == "HOSPITAL_ADMIN" and a["hospital"]["code"] == "HOSP-01")
        cls.h1_pharm = next(a for a in accts if a["role"] == "PHARMACY_DIRECTOR" and a["hospital"]["code"] == "HOSP-01")
        s_admin = cls.client.post("/api/v1/auth/switch", json={"user_id": cls.h1_admin["id"]}).json()
        s_pharm = cls.client.post("/api/v1/auth/switch", json={"user_id": cls.h1_pharm["id"]}).json()
        cls.admin_hdr = {"Authorization": f"Bearer {s_admin['access_token']}"}
        cls.pharm_hdr = {"Authorization": f"Bearer {s_pharm['access_token']}"}

    @classmethod
    def tearDownClass(cls) -> None:
        app.dependency_overrides.clear()
        cls.engine.dispose()
        cls._tmpdir.cleanup()

    def test_inventory_invalid_qty_duplicate_batch_expired_isolation_and_aggregation(self) -> None:
        hosp_detail = self.client.get("/api/v1/hospitals/current", headers=self.admin_hdr).json()
        pharm_dept = next(d for d in hosp_detail["departments"] if d["code"] == "PHARM")
        meds = self.client.get("/api/v1/medicines", headers=self.admin_hdr).json()
        med = meds[0]
        sup = self.client.get("/api/v1/suppliers", headers=self.admin_hdr).json()[0]
        today = date.today()

        # Negative quantity rejected
        neg_resp = self.client.post(
            "/api/v1/inventory/batches",
            json={
                "department_id": pharm_dept["id"],
                "medicine_id": med["id"],
                "supplier_id": sup["id"],
                "batch_number": "ISO-NEG-01",
                "quantity_on_hand": -10,
                "unit_cost_usd": 5.0,
                "manufactured_date": (today - timedelta(days=10)).isoformat(),
                "expiry_date": (today + timedelta(days=90)).isoformat(),
            },
            headers=self.admin_hdr,
        )
        assert neg_resp.status_code in (400, 422)

        # Create valid batch then reject duplicate batch_number
        ok_resp = self.client.post(
            "/api/v1/inventory/batches",
            json={
                "department_id": pharm_dept["id"],
                "medicine_id": med["id"],
                "supplier_id": sup["id"],
                "batch_number": "ISO-DUP-01",
                "quantity_on_hand": 15,
                "unit_cost_usd": 5.0,
                "manufactured_date": (today - timedelta(days=10)).isoformat(),
                "expiry_date": (today + timedelta(days=90)).isoformat(),
            },
            headers=self.admin_hdr,
        )
        assert ok_resp.status_code == 201, ok_resp.text
        dup_resp = self.client.post(
            "/api/v1/inventory/batches",
            json={
                "department_id": pharm_dept["id"],
                "medicine_id": med["id"],
                "supplier_id": sup["id"],
                "batch_number": "ISO-DUP-01",
                "quantity_on_hand": 5,
                "unit_cost_usd": 5.0,
                "manufactured_date": (today - timedelta(days=10)).isoformat(),
                "expiry_date": (today + timedelta(days=90)).isoformat(),
            },
            headers=self.admin_hdr,
        )
        assert dup_resp.status_code in (400, 409)

        # Department aggregation matches sum of batches
        summary = self.client.get("/api/v1/inventory/summary", headers=self.admin_hdr).json()
        batches = self.client.get("/api/v1/inventory/batches", headers=self.admin_hdr).json()
        med_item = next(i for i in summary["items"] if i["medicine_id"] == med["id"])
        batch_sum = sum(b["quantity_on_hand"] for b in batches if b["medicine_id"] == med["id"])
        assert med_item["total_quantity"] == batch_sum

    def test_forecasting_sparse_zero_spike_incoming_and_chronological_backtest(self) -> None:
        today = date.today()
        lots = [FefoLot(expiry_date=today + timedelta(days=60), quantity=100.0)]

        # Zero history -> no fabricated demand or accuracy
        res_zero = run_medicine_forecast(
            consumption_by_date={},
            fefo_lots=lots,
            scheduled_deliveries=[],
            criticality="HIGH",
            supplier_lead_time_days=5.0,
            lead_time_std_days=1.0,
            configured_safety_stock=10,
            today=today,
            horizon_days=30,
        )
        assert res_zero.insufficient_history is True
        assert res_zero.forecast_daily_avg == 0.0
        assert res_zero.backtest.test_days == 0
        assert res_zero.backtest.wape_pct is None

        # Sparse 3-day history
        sparse_records = {today - timedelta(days=i): 4.0 for i in range(3)}
        res_sparse = run_medicine_forecast(
            consumption_by_date=sparse_records,
            fefo_lots=lots,
            scheduled_deliveries=[],
            criticality="MEDIUM",
            supplier_lead_time_days=4.0,
            lead_time_std_days=0.5,
            configured_safety_stock=10,
            today=today,
            horizon_days=30,
        )
        assert res_sparse.insufficient_history is True
        assert res_sparse.backtest.test_days == 0

        # 30-day history with 1 sudden spike -> spike_detected & damped
        spike_records = {today - timedelta(days=i): 10.0 for i in range(30)}
        spike_records[today - timedelta(days=1)] = 45.0
        res_spike = run_medicine_forecast(
            consumption_by_date=spike_records,
            fefo_lots=lots,
            scheduled_deliveries=[],
            criticality="CRITICAL",
            supplier_lead_time_days=4.0,
            lead_time_std_days=0.5,
            configured_safety_stock=20,
            today=today,
            horizon_days=30,
        )
        assert res_spike.spike_detected is True
        assert res_spike.forecast_daily_avg < 25.0

        # Confirmed incoming delivery extends ending stock
        res_with_po = run_medicine_forecast(
            consumption_by_date=spike_records,
            fefo_lots=lots,
            scheduled_deliveries=[
                ScheduledDelivery(
                    delivery_date=today + timedelta(days=3),
                    quantity=600.0,
                    shelf_life_days=365,
                    source_label="PO-TEST",
                )
            ],
            criticality="CRITICAL",
            supplier_lead_time_days=4.0,
            lead_time_std_days=0.5,
            configured_safety_stock=20,
            today=today,
            horizon_days=30,
        )
        assert res_with_po.confirmed_incoming_units == 600
        assert res_with_po.projected_ending_stock > res_spike.projected_ending_stock

    def test_redistribution_stock_conservation_and_invalid_state_transition(self) -> None:
        dash = self.client.get("/api/v1/intra-hospital/transfers", headers=self.pharm_hdr).json()
        if not dash["recommendations"]:
            return
        rec = dash["recommendations"][0]
        donor = rec["donors"][0]
        qty = min(2, donor["recommended_allocation_units"])

        created = self.client.post(
            "/api/v1/intra-hospital/transfers",
            json={
                "medicine_id": rec["medicine_id"],
                "source_department_id": donor["source_department_id"],
                "destination_department_id": rec["destination_department_id"],
                "batch_id": donor["batch_id"],
                "quantity_requested": qty,
                "reason": "Stock conservation test",
            },
            headers=self.pharm_hdr,
        )
        assert created.status_code == 201
        tr_id = created.json()["id"]

        # Invalid state transition: cannot dispatch REQUESTED transfer before approval
        bad_dispatch = self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/dispatch",
            json={"notes": "Skip approve"},
            headers=self.pharm_hdr,
        )
        assert bad_dispatch.status_code == 400

        with self.TestSession() as db:
            before_total = sum(
                b.quantity_on_hand
                for b in db.query(InventoryBatch).filter(
                    InventoryBatch.hospital_id == self.h1_pharm["hospital"]["id"],
                    InventoryBatch.medicine_id == rec["medicine_id"],
                )
            )

        assert self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/approve",
            json={"quantity_approved": qty},
            headers=self.pharm_hdr,
        ).status_code == 200
        assert self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/dispatch",
            json={"notes": "Ship"},
            headers=self.pharm_hdr,
        ).status_code == 200
        assert self.client.post(
            f"/api/v1/intra-hospital/transfers/{tr_id}/receive",
            json={"quantity_received": qty},
            headers=self.pharm_hdr,
        ).status_code == 200

        with self.TestSession() as db:
            after_total = sum(
                b.quantity_on_hand
                for b in db.query(InventoryBatch).filter(
                    InventoryBatch.hospital_id == self.h1_pharm["hospital"]["id"],
                    InventoryBatch.medicine_id == rec["medicine_id"],
                )
            )
        assert before_total == after_total, (before_total, after_total)

    def test_mocked_gemini_function_calling_and_timeout_fallback(self) -> None:
        reset_rate_limits()
        # 1. Mocked Gemini tool-call round -> grounded answer
        tool_resp = MagicMock()
        tool_resp.raise_for_status.return_value = None
        tool_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "get_hospital_inventory",
                                    "args": {"limit": 5},
                                }
                            }
                        ]
                    }
                }
            ]
        }
        final_resp = MagicMock()
        final_resp.raise_for_status.return_value = None
        final_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [{"text": "St. Jude inventory has been retrieved via read-only tool."}]
                    }
                }
            ]
        }

        mock_client = MagicMock()
        mock_client.post.side_effect = [tool_resp, final_resp]
        with (
            patch("app.services.copilot_service._get_gemini_key", return_value="AIzaMockedTestKey12345678901234567890"),
            patch("app.services.copilot_service._get_gemini_http_client", return_value=mock_client),
        ):
            r = self.client.post(
                "/api/v1/copilot/chat",
                json={"message": "Summarize our current hospital stock status."},
                headers=self.admin_hdr,
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["engine"] == "gemini"
            assert body["data_sources"][0]["tool_name"] == "get_hospital_inventory"

        # 2. Mocked Gemini timeout -> graceful deterministic fallback
        mock_timeout_client = MagicMock()
        mock_timeout_client.post.side_effect = httpx.TimeoutException("Timed out")
        with (
            patch("app.services.copilot_service._get_gemini_key", return_value="AIzaMockedTestKey12345678901234567890"),
            patch("app.services.copilot_service._get_gemini_http_client", return_value=mock_timeout_client),
        ):
            r_fb = self.client.post(
                "/api/v1/copilot/chat",
                json={"message": "Which medicines are running out this week?"},
                headers=self.admin_hdr,
            )
            assert r_fb.status_code == 200, r_fb.text
            assert r_fb.json()["engine"] == "deterministic_fallback"


if __name__ == "__main__":
    unittest.main()
