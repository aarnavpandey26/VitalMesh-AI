# VitalMesh AI — Hackathon Demo Script & Walkthrough (`DEMO.md`)

This guide provides a **reproducible, deterministic 3-minute presentation script** and step-by-step walkthrough for **Hospital A (`HOSP-01` — Metro General Hospital)** using real database records and live deterministic engines (zero hardcoded results).

> **Before Starting Any Demo:** Log in as **Hospital A Admin (`HOSP-01`)** in the top-right Hospital Account Switcher and click **Reset Demo** (in the top bar) to restore the deterministic baseline dataset.

---

## 3-Minute Hackathon Presentation Script

| Time | Segment | What to Show & Say |
|---|---|---|
| **0:00 – 0:25** | **Problem & Overview (`/`)** | Open **Overview** for `HOSP-01` (Metro General Hospital). Point to the 4 KPI cards, **Data Freshness (`FRESH`, 92.0% confidence)**, **3-Factor Department Health Scores** (`Shortage /40 · Expiry /30 · Coverage /30`), and **Top 5 Priority Actions**. *"Hospitals simultaneously face ward-level stockouts and expired medicine wastage. VitalMesh solves this with a two-tier redistribution engine: intra-hospital first, inter-hospital second, procurement third."* |
| **0:25 – 0:55** | **Scenario 1: Internal Redistribution (`/internal-transfers`)** | Open **Internal Transfers**. Highlight **`Atorvastatin Calcium` → `OPD 2`** (`425 u` deficit) matched safely with **`Cardiology`** (`VM-01-CARD-30-1107`, `425 u`). Click **Why this recommendation?** or show donor safety protection. Click **Request Transfer → Approve → Dispatch → Receive → Complete** to demonstrate atomic reservation, stock movement, and forecast recalculation. |
| **0:55 – 1:25** | **Scenario 2: External Exchange (`/exchange` & `/transfers`)** | Open **Medicine Exchange**. Show **`Norepinephrine Bitartrate`** (ICU critical vasopressor) or **`Pembrolizumab`** where no internal donor exists, and peer hospital **`HOSP-05`** / **`HOSP-02`** is matched with full selection & rejection explanations. Submit the request, switch to the donor hospital in the top-right switcher, and **Approve** to show donor safety stock protection & reservation. |
| **1:25 – 1:55** | **Scenario 3: Expiry Rescue (`/expiry-rescue`)** | Switch back to `HOSP-01` and open **Expiry Rescue**. Show the strict separation of **Predicted Risk (`394 u`, `$27,255.62`)** vs. **Actual Expired (`385 u`)** and **Recoverable Units (`215 u`)**. Highlight batch **`VM-01-PHARM-14-1052` (`Insulin Glargine`, 10d left, 286 predicted unused)** → click **Rescue Medicine** to prefill a safe `107 u` transfer to **`OPD 1`** (or **`VM-01-OPD2-19-1070` `Cefepime HCl`** → `64 u` to **`ICU`**). |
| **1:55 – 2:20** | **Scenario 4: Procurement (`/procurement`)** | Open **Procurement**. Show **`Propofol Emulsion`** (`HIGH`, `PROCURE_REMAINING`, `0` internal / `0` external feasible) recommending **`2,898 u`** from **`Cascade IV & Critical Fluids`**. Click **Draft PO** to show side-by-side supplier reliability scorecards (`0–100`), create a draft PO (not counted as guaranteed stock until approved), and note duplicate-order protection (`409`). |
| **2:20 – 2:40** | **Scenario 5: AI Copilot (Bottom-Right Panel)** | Click **VitalMesh Copilot** at the bottom-right. Ask: *"Which medicines are running out this week?"* followed by *"Can Cardiology supply OPD 2?"*. Point out exact live quantities, structured tables, page links, and data source timestamps. |
| **2:40 – 3:00** | **Scenario 6: Impact & What-If Simulator (`/analytics`)** | Open **Impact Analytics**. Show **Measured** vs. **Estimated** KPIs, then click the **What-If Simulator** tab. Set **Demand Surge = `+80%`**, **Supplier Delay = `+5 days`**, take **`HOSP-02` offline**, and click **Run What-If Simulation**. Show **Baseline (`26`) → No Action (`30`) → With VitalMesh (`28` stockouts, `15,054 u` covered)** with `SIMULATED · READ-ONLY` guarantee. |

---

## Detailed Step-by-Step Scenarios (Hospital A / `HOSP-01`)

### Scenario 1: Internal Redistribution (`Cardiology → OPD 2`)
1. Navigate to **Internal Transfers** (`/internal-transfers`).
2. Locate **`Atorvastatin Calcium` → `OPD 2`** (`425 u` deficit; donor **`Cardiology`**, batch `VM-01-CARD-30-1107`, `425 u` transferable surplus above Cardiology's protected floor).
3. Click **Request Transfer (425 u)** → status becomes `REQUESTED`.
4. Switch to the **Transfer Workflow** tab and step through:
   - **Approve** → reserves `425 u` on `VM-01-CARD-30-1107` (preventing double allocation).
   - **Dispatch** → atomically deducts `425 u` from Cardiology's batch.
   - **Confirm Receipt** → atomically credits `425 u` into `OPD 2` and recalculates shortage forecasts.
   - **Complete** → finalizes the workflow and records immutable `AuditLog` entries.
5. **Expected Outcome:** `OPD 2` stock increases by `425 u`, `Cardiology` remains safely above its forecast + safety stock + emergency reserve floor, and `OPD 2`'s shortage forecast clears.

### Scenario 2: External Redistribution (`ICU` Shortage, No Internal Donor)
1. Navigate to **Medicine Exchange** (`/exchange`).
2. Locate **`Norepinephrine Bitartrate`** (`758 u` unresolved external deficit, `0` internal coverable; donor **`HOSP-05`**, `14 u` shareable surplus) or **`Pembrolizumab`** (`93 u` deficit; cold-chain donor **`HOSP-02`**, `40 u`).
3. Expand **Rejected Donors** to show why other peer hospitals were excluded (e.g., `NO_PROTECTED_SURPLUS` or `COLD_CHAIN_INCOMPATIBLE`).
4. Click **Request External Transfer**, then switch to the donor hospital account (`HOSP-02` or `HOSP-05`) in the top-right switcher.
5. Open **Transfer Requests** (`/transfers`) → **Incoming** tab → click **Approve** to reserve stock safely without breaching donor safety floors.

### Scenario 3: Predictive Expiry Rescue
1. Switch back to **`HOSP-01`** and navigate to **Expiry Rescue** (`/expiry-rescue`).
2. Review KPIs: **Predicted Units at Risk (`394 u`, `$27,255.62`)** clearly separated from **Actual Expired Wastage (`385 u`)**, with **`215 u` Recoverable**.
3. Locate **`VM-01-PHARM-14-1052` (`Insulin Glargine`, `PHARM`, 10d left, 286 predicted unused)** or **`VM-01-OPD2-19-1070` (`Cefepime HCl`, `OPD 2`, 12d left, 64 predicted unused)**.
4. Click **Rescue Medicine** → review prefilled safe transfer quantity (`107 u` to `OPD 1`, or `64 u` to `ICU`) → click **Submit Rescue Request**.
5. **Expected Outcome:** A human-reviewed internal transfer request is created with zero duplicate allocation and reduced predicted expiry wastage.

### Scenario 4: Intelligent Procurement
1. Navigate to **Procurement** (`/procurement`).
2. Locate **`Propofol Emulsion`** (`HIGH`, `PROCURE_REMAINING`, `0` internal / `0` external feasible, **`2,898 u`** recommended from **`Cascade IV & Critical Fluids`**).
3. Click **Why this recommendation?** to see exact calculation inputs in Copilot, then click **Draft PO**.
4. Compare eligible suppliers by reliability score (`0–100`), effective lead time (including average delays), and cost, then click **Save as Draft PO**.
5. **Expected Outcome:** Draft PO appears in **Draft & Active POs** (not counted as confirmed incoming stock until **Approve** is clicked; inventory updates only upon **Confirm Receipt**).

### Scenario 5: VitalMesh AI Copilot Questions
Click **VitalMesh Copilot** (bottom-right) and test:
- *"What medicines are running out this week?"* → calls `get_stockout_predictions(horizon_days=7)` with live table & days-of-supply.
- *"Which departments have surplus insulin?"* → calls `get_surplus_inventory` showing department transferable surplus.
- *"Can Cardiology supply OPD 2?"* → calls `find_internal_donors` confirming `Atorvastatin Calcium` (`425 u` from `Cardiology` to `OPD 2`).
- *"Can another hospital supply amoxicillin?"* → calls `find_external_donors` checking shareable peer surplus.
- *"Which medicines can be rescued from expiry?"* → calls `get_expiry_risks` showing `394 u` predicted risk and `215 u` recoverable.
- *"What should we purchase immediately?"* → calls `get_procurement_recommendations` showing urgent POs and budget.
- *"What dose of amoxicillin should I prescribe to treat my patient?"* → triggers clinical guardrail refusal.

### Scenario 6: Impact Analytics & What-If Simulation
1. Navigate to **Impact Analytics** (`/analytics`).
2. Review **Measured** (persisted DB transfers, dispensing, fulfilment rate) vs. **Estimated** (expiry units rescuable, procurement cost avoided) metrics.
3. Click **What-If Simulator** → set **Demand Surge = `+80%`**, **Supplier Delay = `+5 days`**, toggle **`HOSP-02` Offline**, and click **Run What-If Simulation**.
4. **Expected Outcome:** Baseline (`26` stockouts) → Unmitigated Shock (`30` stockouts) → With VitalMesh Interventions (`28` stockouts, `15,054 u` covered), with `live_inventory_modified: false`.

---

## Troubleshooting

| Issue | Resolution |
|---|---|
| Demo data modified during dry run | Click **Reset Demo** in the top bar (as `HOSPITAL_ADMIN` or `NETWORK_ADMIN`), or run `python seed_db.py --force` inside `backend/`. |
| Frontend cannot reach backend (`NetworkError` / CORS) | Confirm FastAPI is running on `http://127.0.0.1:8000` (`curl http://127.0.0.1:8000/health`) and `VITALMESH_CORS_ORIGINS` includes `http://127.0.0.1:5173`. |
| Copilot shows `Deterministic Engine` instead of `Gemini` | Set `VITALMESH_GEMINI_API_KEY` in `.env` and restart Uvicorn. Without a key (or on quota/network error), the deterministic grounded fallback automatically answers all queries using live DB data. |
| Port `8000` or `5173` already in use | Stop existing Uvicorn/Vite processes or pass a different `--port` and update `VITE_API_BASE_URL` in `.env`. |
