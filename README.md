# VitalMesh AI — Healthcare Medicine Supply Intelligence Platform

VitalMesh AI is a full-stack healthcare medicine supply intelligence platform designed to prevent critical drug shortages, eliminate preventable medicine expiry wastage, and coordinate safe two-tier redistribution across hospital departments and regional hospital networks.

---

## 1. Problem Statement

Hospitals face a costly paradox in pharmaceutical supply management:
- **Simultaneous Stockouts & Wastage:** One clinical ward (e.g., ICU or OPD 2) can run out of a critical medicine while a sister department or neighboring hospital holds transferable surplus or near-expiry stock.
- **Reactive Procurement:** Manual spreadsheets fail to combine FEFO (First Expiry, First Out) batch competition, confirmed incoming orders, supplier lead-time delays, and internal surplus—leading to emergency over-ordering or delayed care.
- **Privacy & Governance Barriers:** Hospitals cannot share raw internal inventory or patient-adjacent operational records with peer hospitals, yet still need a safe, auditable way to exchange verified surplus during shortages.

---

## 2. Solution Overview

VitalMesh AI unifies **deterministic supply-chain mathematics**, **atomic workflow governance**, and a **read-only grounded AI Copilot** into one clinical SaaS platform:
- **Department-Derived FEFO Inventory:** Hospital totals are computed directly from department-level FEFO batches—never duplicated and never negative.
- **Predictive Stockout Forecasting:** Damped Holt-EWMA demand forecasting with trend detection, spike damping, FEFO usable-stock depletion, and walk-forward backtesting.
- **Two-Tier Safe Redistribution:** Automatically resolves shortages internally first, then externally across peer hospitals, while mathematically guaranteeing donor departments never suffer a donor-induced shortage.
- **Predictive Expiry Rescue:** Simulates FEFO batch competition across overlapping lots to distinguish **Predicted Wastage** from **Actual Wastage** and match recoverable lots before expiry.
- **Centralized Procurement & What-If Simulation:** Recommends external purchases only for unmet demand after redistribution, scores suppliers on real delivery delays, and lets leaders stress-test demand surges and supply shocks without modifying live inventory.

---

## 3. Unique Two-Tier Redistribution Architecture

VitalMesh enforces a strict **three-step clinical supply hierarchy**:
1. **Tier 1 — Intra-Hospital Redistribution (Minutes, Zero Freight):** Searches sister departments inside the active hospital (`Central Pharmacy`, `Cardiology`, `Emergency`, `ICU`, `OPD 1`, `OPD 2`) while protecting donor forecast demand, minimum safety stock, emergency reserves, and active reservations.
2. **Tier 2 — Inter-Hospital Medicine Exchange (Hours, Privacy-Preserving):** For unresolved deficits, matches external peer hospitals using **only published shareable surplus** (never exposing private internal shortages), validating cold-chain hub certification, transit windows, and expiry buffers, with automatic rematching on rejection.
3. **Tier 3 — Intelligent Procurement (Days, Supplier-Scored):** Generates purchase recommendations strictly for remaining unmet demand (plus parallel urgent procurement when transfers cannot arrive before predicted stockout).

---

## 4. Coverage of All Five Mandatory Challenge Requirements

1. **Predictive Stockout Prevention:** Genuine Python time-series engine (7d/30d MA, damped Holt-EWMA, trend/CV/spike detection, FEFO depletion with confirmed incoming stock & expiry, 0–100 urgency score, walk-forward backtesting).
2. **Intra-Hospital & Inter-Hospital Redistribution:** Full donor-safe matching, partial & split fulfilment, atomic stock reservation/dispatch/receipt lifecycle, rejection rematching, and immutable audit logs.
3. **Predictive Expiry Rescue:** Batch-level FEFO competition simulation, strict Predicted vs. Actual wastage separation, transparent 0–100 Rescue Score, and one-click prefilled internal/external rescue transfers.
4. **Intelligent Procurement Planning:** 3-step decision hierarchy, supplier reliability scorecards (on-time rate, fulfilment, average delays), draft/approve/receive PO workflow, duplicate-order prevention (`409`), and CSV export.
5. **Grounded AI Copilot & Standout Analytics:** Floating bottom-right Copilot powered by 13 strictly read-only, hospital-scoped tools (Gemini function-calling + deterministic fallback), "Why this recommendation?" explanations, `Ctrl+K` Universal Search, 3-factor Department Health Scores, Smart Notifications, Measured vs. Estimated Impact Analytics, and a Read-Only What-If Simulator.

---

## 5. Technology Stack

| Layer | Technologies |
|---|---|
| **Frontend** | React 18, TypeScript 5.7, Vite 6, Tailwind CSS 3, shadcn/ui (Radix Primitives), Recharts, Lucide React |
| **Backend** | Python 3.11+, FastAPI, SQLAlchemy 2.0, Pydantic v2, PyJWT, httpx, Uvicorn |
| **Database** | SQLite (WAL mode, foreign-key enforcement, composite query indexes) |
| **AI Layer** | Google Gemini API (configurable model via `VITALMESH_GEMINI_MODEL`, backend-only credentials) + Deterministic Grounded Fallback |

---

## 6. System Architecture

```mermaid
flowchart TB
    UI["React + TypeScript SPA (Vite, 12 Lazy-Loaded Pages)"]
    CP["Floating VitalMesh AI Copilot & Ctrl+K Search"]
    API["FastAPI REST API (/api/v1) + JWT & RBAC Guard"]

    subgraph Engines["Deterministic Python Intelligence Engines"]
        FC["Stockout Forecasting\n(Holt-EWMA + FEFO + Backtest)"]
        INTRA["Tier 1: Intra-Hospital\nRedistribution & Donor Safety"]
        INTER["Tier 2: Inter-Hospital\nExchange & Privacy Filter"]
        EXP["Batch FEFO Competition\n& Expiry Rescue Scorer"]
        PROC["Tier 3: Procurement\n& Supplier Scorecards"]
        SIM["Read-Only What-If\nStress-Test Simulator"]
    end

    subgraph AI["Read-Only AI Orchestrator"]
        TOOLS["13 Hospital-Scoped Read-Only Tools"]
        LLM["Gemini Function-Calling\n(with Deterministic Fallback)"]
    end

    DB[("SQLite Persistent DB\n(WAL + FK + Indexes + AuditLog)")]

    UI --> API
    CP --> API
    API --> Engines
    API --> AI
    LLM <--> TOOLS
    TOOLS --> Engines
    Engines --> DB
    API --> DB
```

---

## 7. Forecasting & Optimization Methodology

- **Demand Forecasting:** Combines 7-day and 30-day moving averages with damped Holt-EWMA (`alpha=0.28`, `beta=0.12`, damping `phi=0.85`). Demand spikes (>2.2σ) are detected and damped to prevent whip-saw over-ordering.
- **Safety Stock & Urgency:** `safety_stock = max(configured_policy, z(criticality) * sqrt(lead_time * std_d^2 + mean_d^2 * std_lt^2))`. Shortage urgency (`0–100`) blends days-of-supply vs. supplier lead time, criticality tier, and stockout horizon.
- **FEFO Competition Simulation:** Simulates daily consumption across all overlapping batches of `(department, medicine)` ordered by earliest expiry first, guaranteeing later-expiring batches never overestimate local consumption.
- **Donor Shortage Prevention:** Transfers are capped by `donor_usable - (forecast_demand + safety_stock + emergency_reserve + existing_reservations)` and double-checked via post-transfer FEFO depletion binary search.

---

## 8. Database Structure

12 persistent SQLAlchemy tables in `backend/app/models/`:
- **Network & Auth:** `hospitals` (6), `departments` (36 — 6 per hospital), `user_accounts` (9 demo accounts)
- **Catalog & Supply:** `medicines` (30 with strength/dosage form/criticality/storage), `suppliers` (8 with lead times, reliability & cold-chain flags)
- **Inventory & Telemetry:** `department_safety_stocks` (480), `inventory_batches` (657 FEFO lots with non-negative constraints), `daily_consumption_records` (43,200 rows — 90 days of history, indexed on `(hospital_id, department_id, medicine_id, record_date)`)
- **Operations & Governance:** `internal_transfers`, `transfer_requests`, `purchase_orders` (42), `audit_logs`

---

## 9. Installation & Startup Instructions

### Prerequisites
- Python 3.11+
- Node.js 18+ & npm

### Step 1: Clone & Configure Environment
```bash
cp .env.example .env
```
Edit `.env` and set `VITALMESH_SECRET_KEY` (at least 16 characters; generate a random 64-char secret for production).

### Step 2: Backend Setup & Seed
```bash
cd backend
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -r requirements.txt
python seed_db.py --force
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Step 3: Frontend Setup
```bash
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```
Open **`http://127.0.0.1:5173`** (API docs: `http://127.0.0.1:8000/docs`).

---

## 10. Environment Variables

See [`.env.example`](./.env.example). All secrets stay backend-only and are excluded by `.gitignore`:
- `VITALMESH_SECRET_KEY` — Required JWT signing secret.
- `VITALMESH_ENVIRONMENT` — Runtime environment (`development` vs `production`).
- `VITALMESH_ENABLE_DEMO_MODE` — Enables simulated demo account switching & reset (`true` in development; automatically blocked when `VITALMESH_ENVIRONMENT=production`).
- `VITALMESH_DATABASE_URL` — SQLite database path (default `sqlite:///./data/vitalmesh.db`).
- `VITALMESH_CORS_ORIGINS` — Allowed frontend origins (`http://localhost:5173,http://127.0.0.1:5173`).
- `VITALMESH_GEMINI_API_KEY` — Optional Gemini API key (backend-only; never sent to browser).
- `VITALMESH_GEMINI_MODEL` — Configurable Gemini model ID (default `gemini-2.5-flash`).
- `VITE_API_BASE_URL` — Frontend API base URL (`http://127.0.0.1:8000/api/v1`).

---

## 11. Demo Accounts & Usage Instructions

Use the top-right **Hospital Account Switcher** to switch hospitals and test RBAC permissions:
- **`HOSP-01` (Metro General Hospital — Hospital A):** `NETWORK_ADMIN`, `HOSPITAL_ADMIN`, `PHARMACY_DIRECTOR` (full access + **Reset Demo** for admins)
- **`HOSP-02` – `HOSP-05`:** Peer regional hospitals (`HOSPITAL_ADMIN` / `PHARMACY_DIRECTOR`) for inter-hospital transfer approval & dispatch
- **`HOSP-06`:** `CLINICAL_VIEWER` (read-only inventory/forecasts; restricted from `orders:read`, `transfers:write`, `audit:read`)

See [`DEMO.md`](./DEMO.md) for the complete 3-minute hackathon presentation script and Scenarios 1–6 walkthrough.

### Role–Permission & Scope Matrix

Every API endpoint, CSV export, analytics query, transfer operation, and Copilot tool enforces server-side `UserAccount.role`, `UserHospitalAssignment`, and optional `UserAccount.assigned_department_id`:

| Role | Hospital Scope | Department Scope | `hospital:read` / `network:read` | `inventory:read` | `inventory:write` | `orders:read` / `suppliers:read` | `orders:write` | `transfers:read` | `transfers:write` | `audit:read` / Demo Reset |
|---|---|---|---|---|---|---|---|---|---|---|
| `NETWORK_ADMIN` | Explicitly assigned hospitals (6 in demo) | Hospital-wide | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes (demo mode only) |
| `HOSPITAL_ADMIN` | Single assigned hospital | Hospital-wide | Yes | Yes | Yes | Yes | Yes | Yes | Yes | Yes (demo mode only) |
| `PHARMACY_DIRECTOR` | Single assigned hospital | Hospital-wide | Yes | Yes | Yes | Yes | Yes | Yes | Yes | No |
| `CLINICAL_VIEWER` | Single assigned hospital | Hospital-wide (`HOSP-01`) or single department (`HOSP-06` `ED`) | Yes | Yes (scoped) | No | No | No | No | No | No |

Security guarantees:
- **No client trust:** `role`, `hospital_id`, and `department_id` come from server-side database assignments; tampered JWT role claims (`401`) or unassigned hospital/department requests (`403`) are rejected.
- **Unassigned users:** Accounts with zero `UserHospitalAssignment` records receive `403 Access Denied`.
- **Network privacy:** `network:read` exposes only explicitly shared surplus metadata; private department batches and internal shortages remain isolated.
- **Demo isolation:** `/auth/demo-accounts`, `/auth/switch`, `/auth/demo-reset`, and demo-flagged JWTs are blocked when `VITALMESH_ENVIRONMENT=production` or `VITALMESH_ENABLE_DEMO_MODE=false`.

---

## 12. Verified Test Results

All automated test suites, type checks, production builds, and live endpoint checks pass (full details in [`QUALITY_REPORT.md`](./QUALITY_REPORT.md)):
- **Backend Unittests (`test_inter_hospital`, `test_redistribution`, `test_forecasting`, `test_inventory_crud`):** 15 / 15 passed
- **Phase 7 Expiry Rescue (`test_expiry_rescue.py`):** 4 / 4 passed
- **Phase 8 Procurement (`test_procurement.py`):** 3 / 3 passed
- **Phase 9 AI Copilot (`test_copilot.py`):** 4 / 4 passed
- **Phase 10 Standout Features (`test_phase10.py`):** 3 / 3 passed
- **API & Live Verification (`verify_api.py`, `verify_live.py`):** All 11 pages + Copilot + What-If Simulator verified HTTP 200 + CORS
- **Frontend Production Build (`tsc -b && vite build`):** 0 errors, 0 warnings (`index-*.js` reduced to `114.44 kB` / `35.74 kB` gzip via lazy route splitting)

---

## 13. Limitations & Future Scope

- **Simulated Telemetry & Demo Auth:** Uses deterministic simulated hospital data (`seed_random_seed=20260401`) and a demo account switcher rather than live EHR/ERP HL7/FHIR feeds or enterprise OAuth2/OIDC SSO.
- **Database & Scaling:** SQLite is ideal for local/hackathon portability; production multi-hospital deployments should migrate to PostgreSQL with Redis TTL caching for cross-hospital surplus scans.
- **Automated UI Testing:** Frontend verification currently uses TypeScript compilation, Vite bundling, and live API contract checks; adding Playwright E2E and Vitest component tests is planned next.
- **Future Scope:** Live FHIR/HL7 dispensing ingestion, barcode/GS1 lot scanning, cold-chain IoT temperature telemetry, and automated EDI 850/856 supplier integration.
