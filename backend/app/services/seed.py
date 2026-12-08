import math
import random
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import UserRole
from app.services import cache_service
from app.models import (
    AuditLog,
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
    UserAccount,
    UserHospitalAssignment,
)
from app.services.geo import estimate_transit_hours, estimate_transport_cost_usd, haversine_km


HOSPITAL_BLUEPRINTS = [
    {
        "code": "HOSP-01",
        "name": "St. Jude Metropolitan Medical Center",
        "tier": "Tertiary Academic Hub",
        "city": "Seattle",
        "state": "WA",
        "region": "Puget Sound North",
        "latitude": 47.6097,
        "longitude": -122.3331,
        "bed_capacity": 720,
        "is_cold_chain_hub": True,
        "scale": 1.35,
    },
    {
        "code": "HOSP-02",
        "name": "Cascade Regional Trauma Center",
        "tier": "Level I Trauma Center",
        "city": "Bellevue",
        "state": "WA",
        "region": "Eastside Corridor",
        "latitude": 47.6101,
        "longitude": -122.2015,
        "bed_capacity": 480,
        "is_cold_chain_hub": True,
        "scale": 1.10,
    },
    {
        "code": "HOSP-03",
        "name": "Harborview General Hospital",
        "tier": "Urban Acute Care",
        "city": "Tacoma",
        "state": "WA",
        "region": "South Sound",
        "latitude": 47.2529,
        "longitude": -122.4443,
        "bed_capacity": 390,
        "is_cold_chain_hub": False,
        "scale": 0.95,
    },
    {
        "code": "HOSP-04",
        "name": "Evergreen Children's Specialty Hospital",
        "tier": "Pediatric & Specialty Hub",
        "city": "Everett",
        "state": "WA",
        "region": "North Sound",
        "latitude": 47.9790,
        "longitude": -122.2021,
        "bed_capacity": 260,
        "is_cold_chain_hub": True,
        "scale": 0.78,
    },
    {
        "code": "HOSP-05",
        "name": "Olympia Valley Community Hospital",
        "tier": "Community Medical Center",
        "city": "Olympia",
        "state": "WA",
        "region": "Capital Basin",
        "latitude": 47.0379,
        "longitude": -122.9007,
        "bed_capacity": 210,
        "is_cold_chain_hub": False,
        "scale": 0.65,
    },
    {
        "code": "HOSP-06",
        "name": "Yakima Highland Critical Access Hospital",
        "tier": "Rural Critical Access",
        "city": "Yakima",
        "state": "WA",
        "region": "Central Valley",
        "latitude": 46.6021,
        "longitude": -120.5059,
        "bed_capacity": 95,
        "is_cold_chain_hub": False,
        "scale": 0.42,
    },
]

# Exact 6 departments per hospital
DEPARTMENT_TEMPLATES = [
    ("PHARM", "Central Pharmacy", "Sterile Compounding & Bulk Store", 0.06, 1.15, False),
    ("CARD", "Cardiology", "Cardiac Care & Cath Lab", 0.18, 1.25, True),
    ("ED", "Emergency", "Emergency & Acute Trauma", 0.16, 1.40, True),
    ("ICU", "ICU", "Intensive Critical Care", 0.18, 1.45, True),
    ("OPD1", "OPD 1", "General & Internal Outpatient", 0.22, 1.00, False),
    ("OPD2", "OPD 2", "Specialty & Follow-Up Outpatient", 0.20, 0.95, False),
]

SUPPLIER_BLUEPRINTS = [
    ("SUP-01", "Pacific BioMed Distribution", "Kent", "WA", 47.3809, -122.2348, 1.5, 1, 3, 0.97, True, "orders@pacificbiomed.example", "PRIMARY"),
    ("SUP-02", "Northwest ColdChain Pharma", "Seattle", "WA", 47.5480, -122.3130, 1.8, 1, 3, 0.98, True, "coldchain@nwpharma.example", "PRIMARY"),
    ("SUP-03", "Columbia Valley Therapeutics", "Portland", "OR", 45.5152, -122.6784, 2.8, 2, 5, 0.94, True, "fulfillment@columbiavalley.example", "PREFERRED"),
    ("SUP-04", "SoundCare Generics Supply", "Tacoma", "WA", 47.2330, -122.4180, 2.1, 1, 4, 0.93, False, "supply@soundcare.example", "PREFERRED"),
    ("SUP-05", "Inland Empire Medical Logistics", "Spokane", "WA", 47.6588, -117.4260, 3.6, 2, 6, 0.90, True, "dispatch@inlandmed.example", "REGIONAL"),
    ("SUP-06", "Sierra Biologics Wholesale", "Sacramento", "CA", 38.5816, -121.4944, 4.8, 3, 7, 0.92, True, "biologics@sierrabio.example", "REGIONAL"),
    ("SUP-07", "Cascade IV & Critical Fluids", "Boise", "ID", 43.6150, -116.2023, 4.2, 3, 7, 0.89, False, "fluids@cascadeiv.example", "BACKUP"),
    ("SUP-08", "Bayshore Specialty Oncology", "San Francisco", "CA", 37.7749, -122.4194, 5.4, 4, 8, 0.95, True, "oncology@bayshorespec.example", "SPECIALTY"),
]

# 30 clinically realistic medicines with explicit strength, dosage form, category & assigned departments
MEDICINE_BLUEPRINTS = [
    # (ndc, name, generic, strength, category, dosage_form, uom, criticality, storage, cost, reorder_days, shelf_life, base_daily_demand, dept_codes)
    ("0409-3375-04", "Norepinephrine Bitartrate", "Norepinephrine", "4 mg / 4 mL", "Vasopressor", "IV Vial", "vial", "CRITICAL", "AMBIENT", 18.50, 7, 365, 22, ("ICU", "ED", "PHARM")),
    ("0517-1071-25", "Epinephrine Injection", "Epinephrine", "1 mg / 10 mL", "Resuscitation", "Prefilled Syringe", "syringe", "CRITICAL", "AMBIENT", 14.20, 7, 540, 28, ("ED", "ICU", "CARD")),
    ("42023-164-25", "Vasopressin Injection", "Vasopressin", "20 Units / mL", "Vasopressor", "IV Vial", "vial", "CRITICAL", "REFRIGERATED_2_8C", 162.00, 10, 365, 11, ("ICU", "CARD", "PHARM")),
    ("50242-041-64", "Alteplase (tPA)", "Alteplase", "100 mg", "Thrombolytic", "Lyophilized IV Kit", "kit", "CRITICAL", "REFRIGERATED_2_8C", 4850.00, 14, 365, 3, ("ED", "CARD", "PHARM")),
    ("0409-1215-01", "Propofol Emulsion", "Propofol", "200 mg / 20 mL", "Anesthetic", "IV Vial", "vial", "CRITICAL", "AMBIENT", 12.80, 7, 540, 36, ("ICU", "ED", "PHARM")),
    ("0409-9094-22", "Fentanyl Citrate", "Fentanyl", "100 mcg / 2 mL", "Opioid Analgesic", "Ampule", "ampule", "CRITICAL", "CONTROLLED", 9.60, 10, 730, 42, ("ICU", "ED", "PHARM")),
    ("0781-3155-95", "Meropenem IV", "Meropenem", "1 g", "Carbapenem Antibiotic", "IV Vial", "vial", "CRITICAL", "AMBIENT", 24.40, 10, 540, 26, ("ICU", "PHARM")),
    ("0006-3026-02", "Pembrolizumab", "Pembrolizumab", "100 mg / 4 mL", "Oncology Biologic", "IV Vial", "vial", "CRITICAL", "REFRIGERATED_2_8C", 5420.00, 14, 240, 4, ("PHARM", "OPD2")),

    ("0409-6510-01", "Vancomycin HCl", "Vancomycin", "1 g / 200 mL", "Glycopeptide Antibiotic", "IV Bag", "bag", "HIGH", "AMBIENT", 19.75, 10, 540, 34, ("ICU", "ED", "PHARM")),
    ("0206-8855-16", "Piperacillin-Tazobactam", "Piperacillin/Tazobactam", "3.375 g", "Broad-Spectrum Antibiotic", "IV Vial", "vial", "HIGH", "AMBIENT", 16.30, 10, 540, 38, ("ICU", "ED", "PHARM")),
    ("0409-4902-34", "Amiodarone HCl", "Amiodarone", "150 mg / 3 mL", "Antiarrhythmic", "IV Vial", "vial", "HIGH", "AMBIENT", 15.90, 10, 540, 18, ("CARD", "ED", "ICU")),
    ("0069-0151-01", "Rocuronium Bromide", "Rocuronium", "50 mg / 5 mL", "Neuromuscular Blocker", "IV Vial", "vial", "HIGH", "REFRIGERATED_2_8C", 21.50, 10, 365, 24, ("ICU", "ED")),
    ("0409-2305-17", "Midazolam HCl", "Midazolam", "5 mg / 5 mL", "Sedative", "IV Vial", "vial", "HIGH", "CONTROLLED", 11.40, 10, 730, 30, ("ICU", "CARD")),
    ("0088-2220-33", "Insulin Glargine", "Insulin Glargine", "100 Units / mL", "Endocrine / Insulin", "Prefilled Pen", "pen", "HIGH", "REFRIGERATED_2_8C", 88.00, 12, 365, 25, ("OPD1", "OPD2", "PHARM")),
    ("0002-8215-01", "Regular Human Insulin", "Insulin Regular", "100 Units / mL", "Endocrine / Insulin", "Multi-Dose Vial", "vial", "HIGH", "REFRIGERATED_2_8C", 54.00, 10, 365, 20, ("ICU", "OPD1", "PHARM")),
    ("50242-051-21", "Rituximab", "Rituximab", "500 mg / 50 mL", "Immunotherapy", "IV Vial", "vial", "HIGH", "REFRIGERATED_2_8C", 4180.00, 14, 270, 5, ("PHARM", "OPD2")),
    ("63323-540-11", "Heparin Sodium", "Heparin", "5,000 Units / mL", "Anticoagulant", "IV Vial", "vial", "HIGH", "AMBIENT", 13.10, 10, 730, 44, ("CARD", "ICU", "PHARM")),

    ("0781-3209-95", "Ceftriaxone Sodium", "Ceftriaxone", "1 g", "Cephalosporin Antibiotic", "IV Vial", "vial", "MEDIUM", "AMBIENT", 11.20, 14, 730, 46, ("ED", "OPD1", "PHARM")),
    ("25021-121-20", "Cefepime HCl", "Cefepime", "2 g", "Cephalosporin Antibiotic", "IV Vial", "vial", "MEDIUM", "AMBIENT", 17.80, 12, 540, 29, ("ICU", "OPD2")),
    ("0955-1004-10", "Enoxaparin Sodium", "Enoxaparin", "40 mg / 0.4 mL", "Anticoagulant", "Prefilled Syringe", "syringe", "MEDIUM", "AMBIENT", 22.60, 14, 730, 52, ("CARD", "OPD2", "PHARM")),
    ("0409-1258-30", "Morphine Sulfate", "Morphine", "4 mg / mL", "Opioid Analgesic", "Prefilled Syringe", "syringe", "MEDIUM", "CONTROLLED", 8.90, 12, 730, 35, ("ED", "CARD")),
    ("55513-530-10", "Filgrastim", "Filgrastim", "300 mcg / 0.5 mL", "Hematopoietic Growth", "Prefilled Syringe", "syringe", "MEDIUM", "REFRIGERATED_2_8C", 310.00, 14, 300, 9, ("OPD2", "PHARM")),
    ("0015-3475-30", "Clopidogrel Bisulfate", "Clopidogrel", "75 mg", "Antiplatelet", "Oral Tablet", "tablet", "MEDIUM", "AMBIENT", 4.50, 14, 730, 62, ("CARD", "OPD1", "OPD2")),
    ("0597-0082-01", "Glucagon Emergency Kit", "Glucagon", "1 mg", "Metabolic Rescue", "Emergency Kit", "kit", "MEDIUM", "AMBIENT", 265.00, 14, 540, 7, ("ED", "OPD1")),
    ("0338-0049-04", "Potassium Chloride", "Potassium Chloride", "20 mEq / 100 mL", "Electrolyte", "IV Bag", "bag", "MEDIUM", "AMBIENT", 6.40, 12, 730, 64, ("ICU", "CARD", "PHARM")),

    ("0338-0049-01", "0.9% Sodium Chloride", "Normal Saline", "1000 mL", "IV Crystalloid", "IV Bag", "bag", "STANDARD", "AMBIENT", 3.25, 10, 730, 115, ("ED", "ICU", "PHARM")),
    ("0338-0117-04", "Lactated Ringer's", "Lactated Ringers", "1000 mL", "IV Crystalloid", "IV Bag", "bag", "STANDARD", "AMBIENT", 3.60, 10, 730, 96, ("ED", "PHARM")),
    ("0487-9501-25", "Albuterol Sulfate", "Albuterol", "2.5 mg / 3 mL", "Bronchodilator", "Nebulizer Ampule", "nebule", "STANDARD", "AMBIENT", 4.10, 14, 730, 58, ("ED", "OPD1", "OPD2")),
    ("63323-516-01", "Dexamethasone Phosphate", "Dexamethasone", "4 mg / mL", "Corticosteroid", "IV Vial", "vial", "STANDARD", "AMBIENT", 5.85, 14, 730, 48, ("OPD1", "OPD2", "PHARM")),
    ("0009-0047-22", "Atorvastatin Calcium", "Atorvastatin", "40 mg", "Lipid Lowering", "Oral Tablet", "tablet", "STANDARD", "AMBIENT", 2.90, 14, 730, 72, ("CARD", "OPD1", "OPD2")),
]

DEMO_USERS = [
    ("dr.chen@stjude.vitalmesh.org", "Dr. Elena Chen", "Chief Medical Operations Officer", UserRole.HOSPITAL_ADMIN.value, "HOSP-01"),
    ("m.patel@stjude.vitalmesh.org", "Marcus Patel, PharmD", "Director of Hospital Pharmacy", UserRole.PHARMACY_DIRECTOR.value, "HOSP-01"),
    ("s.okonkwo@stjude.vitalmesh.org", "Dr. Samuel Okonkwo", "Attending ICU Intensivist", UserRole.CLINICAL_VIEWER.value, "HOSP-01"),
    ("r.vance@cascade.vitalmesh.org", "Dr. Rachel Vance", "VP Clinical Supply & Trauma Ops", UserRole.HOSPITAL_ADMIN.value, "HOSP-02"),
    ("d.kim@harborview.vitalmesh.org", "David Kim, PharmD", "Pharmacy Operations Lead", UserRole.PHARMACY_DIRECTOR.value, "HOSP-03"),
    ("l.morales@evergreen.vitalmesh.org", "Dr. Lucia Morales", "Hospital Administrator", UserRole.HOSPITAL_ADMIN.value, "HOSP-04"),
    ("t.nguyen@olympia.vitalmesh.org", "Teresa Nguyen, RPh", "Lead Clinical Pharmacist", UserRole.PHARMACY_DIRECTOR.value, "HOSP-05"),
    ("j.brennan@yakima.vitalmesh.org", "Dr. James Brennan", "Emergency Physician", UserRole.CLINICAL_VIEWER.value, "HOSP-06"),
    ("ops.director@network.vitalmesh.org", "Catherine Ross", "Regional Supply Network Director", UserRole.NETWORK_ADMIN.value, "HOSP-01"),
]


def _pick_supplier(med_storage: str, med_class: str, suppliers: list[Supplier], rng: random.Random) -> Supplier:
    if "Oncology" in med_class or "Immunotherapy" in med_class:
        eligible = [s for s in suppliers if s.cold_chain_capable and s.contract_tier in {"SPECIALTY", "PRIMARY", "REGIONAL"}]
    elif med_storage in {"REFRIGERATED_2_8C", "FROZEN_MINUS_20C"}:
        eligible = [s for s in suppliers if s.cold_chain_capable]
    else:
        eligible = suppliers
    return rng.choice(eligible)


def _compute_batch_status(qty: int, reorder_threshold: int, expiry_date: date, today: date) -> str:
    days_left = (expiry_date - today).days
    if days_left <= 0:
        return "EXPIRED"
    if qty <= 0:
        return "DEPLETED"
    if qty <= max(1, int(reorder_threshold * 0.45)):
        return "CRITICAL_LOW"
    if days_left <= 30:
        return "EXPIRING_SOON"
    if qty <= reorder_threshold:
        return "LOW_STOCK"
    return "ACTIVE"


def seed_database(db: Session, force: bool = False) -> dict[str, int]:
    """Deterministically seed VitalMesh AI with 6 hospitals, 6 departments each, 30 medicines, and 90 days of history."""
    existing_hospitals = db.scalar(select(func.count(Hospital.id))) or 0
    if existing_hospitals > 0 and not force:
        return {"skipped": 1, "hospitals": existing_hospitals}

    if force:
        for model in (
            AuditLog,
            InternalTransfer,
            TransferRequest,
            PurchaseOrder,
            DailyConsumption,
            InventoryBatch,
            DepartmentSafetyStock,
            UserHospitalAssignment,
            UserAccount,
            Department,
            Medicine,
            Supplier,
            Hospital,
        ):
            db.query(model).delete()
        db.commit()

    settings = get_settings()
    rng = random.Random(settings.seed_random_seed)
    today = date.today()
    now_utc = datetime.now(timezone.utc)

    # 1. Hospitals
    hospitals: list[Hospital] = []
    hospital_by_code: dict[str, Hospital] = {}
    hospital_scale: dict[int, float] = {}
    for bp in HOSPITAL_BLUEPRINTS:
        hosp = Hospital(
            code=bp["code"],
            name=bp["name"],
            tier=bp["tier"],
            city=bp["city"],
            state=bp["state"],
            region=bp["region"],
            latitude=bp["latitude"],
            longitude=bp["longitude"],
            bed_capacity=bp["bed_capacity"],
            is_cold_chain_hub=bp["is_cold_chain_hub"],
            created_at=now_utc - timedelta(days=120),
        )
        db.add(hosp)
        hospitals.append(hosp)
    db.flush()

    for hosp, bp in zip(hospitals, HOSPITAL_BLUEPRINTS):
        hospital_by_code[hosp.code] = hosp
        hospital_scale[hosp.id] = bp["scale"]

    # 2. Departments (exact 6 per hospital = 36 total)
    dept_lookup: dict[tuple[int, str], Department] = {}
    all_departments: list[Department] = []
    for hosp in hospitals:
        for code, name, specialty, bed_ratio, demand_mult, is_crit in DEPARTMENT_TEMPLATES:
            beds = max(4, round(hosp.bed_capacity * bed_ratio))
            dept = Department(
                hospital_id=hosp.id,
                code=code,
                name=name,
                specialty=specialty,
                bed_count=beds,
                demand_multiplier=round(demand_mult * rng.uniform(0.94, 1.06), 2),
                is_critical_care=is_crit,
            )
            db.add(dept)
            all_departments.append(dept)
    db.flush()

    for dept in all_departments:
        dept_lookup[(dept.hospital_id, dept.code)] = dept

    # 3. Demo User Accounts & Explicit Server-Side Hospital/Department Assignments
    users: list[UserAccount] = []
    for email, full_name, title, role, hosp_code in DEMO_USERS:
        home_hosp = hospital_by_code[hosp_code]
        assigned_dept_id = None
        if email == "j.brennan@yakima.vitalmesh.org":
            assigned_dept_id = dept_lookup[(home_hosp.id, "ED")].id

        user = UserAccount(
            email=email,
            full_name=full_name,
            title=title,
            role=role,
            hospital_id=home_hosp.id,
            assigned_department_id=assigned_dept_id,
            is_active=True,
            created_at=now_utc - timedelta(days=100),
        )
        db.add(user)
        users.append(user)
    db.flush()

    for user in users:
        target_hospitals = (
            hospitals
            if user.role == UserRole.NETWORK_ADMIN.value
            else [h for h in hospitals if h.id == user.hospital_id]
        )
        for hosp in target_hospitals:
            db.add(
                UserHospitalAssignment(
                    user_id=user.id,
                    hospital_id=hosp.id,
                    created_at=now_utc - timedelta(days=100),
                )
            )
    db.flush()

    # 4. Suppliers
    suppliers: list[Supplier] = []
    for (
        code,
        name,
        city,
        state,
        lat,
        lon,
        avg_lt,
        min_lt,
        max_lt,
        rel,
        cold_chain,
        email,
        tier,
    ) in SUPPLIER_BLUEPRINTS:
        sup = Supplier(
            code=code,
            name=name,
            city=city,
            state=state,
            latitude=lat,
            longitude=lon,
            avg_lead_time_days=avg_lt,
            min_lead_time_days=min_lt,
            max_lead_time_days=max_lt,
            on_time_reliability=rel,
            cold_chain_capable=cold_chain,
            contact_email=email,
            contract_tier=tier,
        )
        db.add(sup)
        suppliers.append(sup)
    db.flush()

    # 5. Medicines (30 total with explicit strength & dosage form)
    medicines: list[Medicine] = []
    med_meta: dict[int, tuple[int, tuple[str, ...]]] = {}
    for (
        ndc,
        name,
        generic,
        strength,
        tclass,
        form,
        uom,
        crit,
        storage,
        cost,
        reorder_days,
        shelf_life,
        base_demand,
        dept_codes,
    ) in MEDICINE_BLUEPRINTS:
        med = Medicine(
            ndc_code=ndc,
            name=name,
            generic_name=generic,
            strength=strength,
            therapeutic_class=tclass,
            dosage_form=form,
            unit_of_measure=uom,
            criticality=crit,
            storage_requirement=storage,
            unit_cost_usd=cost,
            default_reorder_days=reorder_days,
            shelf_life_days=shelf_life,
        )
        db.add(med)
        medicines.append(med)
    db.flush()

    for med, bp in zip(medicines, MEDICINE_BLUEPRINTS):
        med_meta[med.id] = (bp[12], bp[13])

    # 6. Department Safety Stocks, Multi-Batch FEFO Inventory & 90-Day Daily Consumption Records
    safety_stocks_to_create: list[DepartmentSafetyStock] = []
    batches_to_create: list[InventoryBatch] = []
    consumption_rows: list[dict] = []
    batch_seq = 1000

    for h_idx, hosp in enumerate(hospitals):
        scale = hospital_scale[hosp.id]
        for m_idx, med in enumerate(medicines):
            base_demand, dept_codes = med_meta[med.id]
            supplier = _pick_supplier(med.storage_requirement, med.therapeutic_class, suppliers, rng)

            # Weight distribution across assigned departments so sum of shares = 1.0
            weights = [0.46, 0.32, 0.22] if len(dept_codes) == 3 else [0.62, 0.38]

            # Deterministic hospital-wide medicine inventory profile so Surplus, Healthy, At-Risk & Shortage all appear realistically
            med_profile = (h_idx * 7 + m_idx * 3) % 10

            for d_pos, dept_code in enumerate(dept_codes):
                dept = dept_lookup[(hosp.id, dept_code)]
                share = weights[d_pos]
                expected_daily = max(1.0, base_demand * scale * share * dept.demand_multiplier)

                min_safety = max(6, round(expected_daily * med.default_reorder_days))
                par_level = max(min_safety + 8, round(expected_daily * (med.default_reorder_days * 2.2)))

                safety_stocks_to_create.append(
                    DepartmentSafetyStock(
                        hospital_id=hosp.id,
                        department_id=dept.id,
                        medicine_id=med.id,
                        min_safety_stock=min_safety,
                        par_level=par_level,
                        updated_at=now_utc - timedelta(days=10),
                    )
                )

                # Determine realistic target department stock across Surplus / Healthy / At-Risk / Shortage,
                # including realistic intra-hospital imbalances where one ward is short while sister departments hold surplus.
                intra_imbalance = (m_idx % 4 == 1) and len(dept_codes) >= 2
                if h_idx == 0 and med.name == "Atorvastatin Calcium" and dept_code in {"CARD", "OPD2"}:
                    # Deterministic Hospital A demo scenario: OPD 2 faces an upcoming shortage while Cardiology holds transferable surplus
                    if dept_code == "OPD2":
                        dept_qty = max(4, round(min_safety * 0.35))
                    else:
                        dept_qty = max(par_level + 24, round(min_safety * 3.8))
                elif intra_imbalance:
                    if d_pos == 0:
                        dept_qty = max(2, round(min_safety * rng.uniform(0.25, 0.55)))
                    elif d_pos == 1:
                        dept_qty = max(par_level + 18, round(min_safety * rng.uniform(3.2, 4.4)))
                    else:
                        dept_qty = max(par_level + 12, round(min_safety * rng.uniform(2.9, 3.9)))
                elif med_profile == 0:
                    # Shortage
                    dept_qty = max(1, round(min_safety * rng.uniform(0.20, 0.45)))
                elif med_profile in (1, 2):
                    # At-Risk
                    dept_qty = max(3, round(min_safety * rng.uniform(0.65, 1.02)))
                elif med_profile in (8, 9):
                    # Surplus
                    dept_qty = max(par_level + 10, round(min_safety * rng.uniform(2.5, 3.4)))
                else:
                    # Healthy
                    dept_qty = max(min_safety + 4, round(min_safety * rng.uniform(1.30, 1.95)))

                # Split primary department stock into 2 FEFO batches (earlier expiry + fresher lot)
                split_fefo = d_pos == 0 and dept_qty >= 14
                scenario_roll = (h_idx * 31 + m_idx * 17 + d_pos * 7) % 23

                if split_fefo:
                    early_qty = max(4, round(dept_qty * rng.uniform(0.28, 0.42)))
                    late_qty = max(4, dept_qty - early_qty)
                    early_offset = rng.randint(12, 29) if scenario_roll in (4, 11, 18) else rng.randint(40, 95)
                    late_offset = rng.randint(150, max(180, min(med.shelf_life_days - 20, 420)))
                    lot_specs = [
                        (early_qty, early_offset),
                        (late_qty, late_offset),
                    ]
                else:
                    if scenario_roll in (5, 14):
                        offset_days = rng.randint(9, 27)
                    elif scenario_roll == 19 and d_pos == len(dept_codes) - 1:
                        offset_days = -rng.randint(2, 12)
                    else:
                        offset_days = rng.randint(55, max(95, min(med.shelf_life_days - 20, 420)))
                    lot_specs = [(dept_qty, offset_days)]

                for lot_qty, offset_days in lot_specs:
                    expiry_date = today + timedelta(days=offset_days)
                    mfg_date = expiry_date - timedelta(days=med.shelf_life_days)
                    initial_qty = max(lot_qty + rng.randint(8, max(16, lot_qty // 2)), lot_qty)
                    status = _compute_batch_status(lot_qty, min_safety, expiry_date, today)
                    batch_seq += 1
                    batches_to_create.append(
                        InventoryBatch(
                            hospital_id=hosp.id,
                            department_id=dept.id,
                            medicine_id=med.id,
                            supplier_id=supplier.id,
                            batch_number=f"VM-{hosp.code[-2:]}-{dept.code}-{med.id:02d}-{batch_seq}",
                            quantity_on_hand=lot_qty,
                            initial_quantity=initial_qty,
                            reorder_threshold=min_safety,
                            par_level=par_level,
                            unit_cost_usd=round(med.unit_cost_usd * rng.uniform(0.97, 1.03), 2),
                            manufactured_date=mfg_date,
                            expiry_date=expiry_date,
                            received_at=now_utc - timedelta(days=rng.randint(4, 75)),
                            status=status,
                        )
                    )

                # 90-day daily consumption history for this (hospital, department, medicine)
                rolling_stock = max(par_level, dept_qty + round(expected_daily * 6))
                phase_shift = (h_idx * 0.7) + (m_idx * 0.35) + (d_pos * 0.25)
                for day_idx in range(90):
                    rec_date = today - timedelta(days=89 - day_idx)
                    weekday_factor = 0.85 if rec_date.weekday() >= 5 else 1.06
                    seasonal_factor = 1.0 + 0.14 * math.sin((day_idx / 14.0) + phase_shift)
                    surge_factor = 1.50 if (day_idx + h_idx * 5 + m_idx * 3) % 41 == 0 else 1.0
                    noise = rng.uniform(0.84, 1.16)

                    raw_demand = expected_daily * weekday_factor * seasonal_factor * surge_factor * noise
                    consumed = max(0, round(raw_demand))

                    if rolling_stock <= min_safety and day_idx < 86:
                        rolling_stock += par_level

                    opening = rolling_stock
                    stockout = consumed >= opening and opening <= max(2, round(expected_daily * 0.5))
                    actual_consumed = min(consumed, opening) if stockout else consumed
                    closing = max(0, opening - actual_consumed)
                    if day_idx == 89:
                        closing = dept_qty
                    rolling_stock = closing

                    consumption_rows.append(
                        {
                            "hospital_id": hosp.id,
                            "department_id": dept.id,
                            "medicine_id": med.id,
                            "record_date": rec_date,
                            "units_consumed": actual_consumed,
                            "opening_stock": opening,
                            "closing_stock": closing,
                            "stockout_occurred": stockout,
                        }
                    )

    db.add_all(safety_stocks_to_create)
    db.add_all(batches_to_create)
    db.flush()

    chunk_size = 5000
    for i in range(0, len(consumption_rows), chunk_size):
        db.execute(insert(DailyConsumption), consumption_rows[i : i + chunk_size])
    db.flush()

    # 7. Purchase Orders (7 per hospital = 42 total)
    po_statuses = ["DELIVERED", "DELIVERED", "IN_TRANSIT", "IN_TRANSIT", "SUBMITTED", "DELAYED", "DRAFT"]
    po_priorities = ["ROUTINE", "ROUTINE", "EXPEDITED", "EMERGENCY", "ROUTINE", "EXPEDITED", "ROUTINE"]
    po_counter = 100
    hospital_admin_email = {u.hospital_id: u.email for u in users}

    for hosp in hospitals:
        hosp_meds = rng.sample(medicines, 7)
        for idx, med in enumerate(hosp_meds):
            supplier = _pick_supplier(med.storage_requirement, med.therapeutic_class, suppliers, rng)
            status = po_statuses[idx]
            priority = po_priorities[idx]
            dist_km = haversine_km(hosp.latitude, hosp.longitude, supplier.latitude, supplier.longitude)
            lt_days = rng.randint(supplier.min_lead_time_days, supplier.max_lead_time_days)
            days_ago = rng.randint(12, 35) if status == "DELIVERED" else rng.randint(1, 6)
            ordered_dt = now_utc - timedelta(days=days_ago)
            expected_date = ordered_dt.date() + timedelta(days=lt_days)
            actual_date = (
                expected_date + timedelta(days=rng.choice([0, 0, 1]))
                if status == "DELIVERED"
                else None
            )
            qty = max(20, round(med_meta[med.id][0] * hospital_scale[hosp.id] * rng.randint(8, 18)))
            unit_cost = med.unit_cost_usd
            po_counter += 1
            db.add(
                PurchaseOrder(
                    po_number=f"PO-2026-{po_counter:04d}",
                    hospital_id=hosp.id,
                    supplier_id=supplier.id,
                    medicine_id=med.id,
                    quantity_ordered=qty,
                    unit_cost_usd=unit_cost,
                    total_cost_usd=round(qty * unit_cost, 2),
                    status=status,
                    priority=priority,
                    ordered_at=ordered_dt,
                    expected_delivery_date=expected_date,
                    actual_delivery_date=actual_date,
                    distance_km=dist_km,
                    lead_time_days=lt_days,
                    created_by_email=hospital_admin_email.get(hosp.id, "ops.director@network.vitalmesh.org"),
                    notes=f"{priority.title()} replenishment via {supplier.name} ({dist_km} km route).",
                )
            )
    db.flush()

    # 8. Inter-Hospital Transfer Requests (18 across all 6 hospitals)
    import json as _json

    batch_by_hosp_med: dict[tuple[int, int], InventoryBatch] = {}
    for b in batches_to_create:
        if (b.expiry_date - today).days > 14 and b.quantity_on_hand >= 12:
            batch_by_hosp_med.setdefault((b.hospital_id, b.medicine_id), b)

    transfer_pairs = [
        (0, 1), (0, 2), (0, 3), (0, 5),
        (1, 0), (1, 3), (1, 5),
        (2, 4), (2, 0), (2, 5),
        (3, 0), (3, 1), (3, 4),
        (4, 2), (4, 5),
        (5, 4), (1, 2), (0, 4),
    ]
    transfer_statuses = ["REQUESTED", "APPROVED", "DISPATCHED", "COMPLETED", "REQUESTED", "DISPATCHED"]
    transfer_urgencies = ["CRITICAL", "URGENT", "ROUTINE"]
    transfer_reasons = [
        "Mitigate unresolved ICU stockout prior to supplier delivery window",
        "Redistribute short-dated stock (expiring within 30 days) to high-utilization hospital",
        "Cold-chain buffer rebalance following regional cardiac & trauma admission surge",
        "Bridge delayed vendor shipment for critical-tier formulary item",
    ]

    for idx, (src_i, dst_i) in enumerate(transfer_pairs):
        src_h = hospitals[src_i]
        dst_h = hospitals[dst_i]
        med = medicines[(idx * 3) % 18]
        cold_chain = med.storage_requirement in {"REFRIGERATED_2_8C", "FROZEN_MINUS_20C"}
        dist_km = haversine_km(src_h.latitude, src_h.longitude, dst_h.latitude, dst_h.longitude)
        transit_hrs = estimate_transit_hours(dist_km, cold_chain=cold_chain)
        cost_usd = estimate_transport_cost_usd(dist_km, cold_chain=cold_chain)
        status_val = transfer_statuses[idx % len(transfer_statuses)]
        urgency = transfer_urgencies[idx % len(transfer_urgencies)]
        req_dt = now_utc - timedelta(hours=rng.randint(4, 96))
        src_batch = batch_by_hosp_med.get((src_h.id, med.id))
        dest_pharm = dept_lookup.get((dst_h.id, "PHARM"))
        max_safe = max(6, int(src_batch.quantity_on_hand * 0.2)) if src_batch else 15
        qty = min(max_safe, max(6, round(med_meta[med.id][0] * 0.8)))
        req_email = hospital_admin_email.get(dst_h.id, "ops.director@network.vitalmesh.org")
        appr_email = hospital_admin_email.get(src_h.id, "ops.director@network.vitalmesh.org")

        qty_approved = qty if status_val in {"APPROVED", "DISPATCHED", "RECEIVED", "COMPLETED"} else 0
        qty_reserved = qty if status_val == "APPROVED" else 0
        qty_dispatched = qty if status_val in {"DISPATCHED", "RECEIVED", "COMPLETED"} else 0
        qty_received = qty if status_val in {"RECEIVED", "COMPLETED"} else 0

        hist = [
            {
                "status": "REQUESTED",
                "actor_email": req_email,
                "actor_role": UserRole.HOSPITAL_ADMIN.value,
                "note": f"Requested {qty} units of {med.name} from {src_h.code} ({dist_km} km).",
                "timestamp": req_dt.isoformat(),
            }
        ]
        if status_val in {"APPROVED", "DISPATCHED", "COMPLETED"}:
            hist.append(
                {
                    "status": "APPROVED",
                    "actor_email": appr_email,
                    "actor_role": UserRole.HOSPITAL_ADMIN.value,
                    "note": f"Approved & reserved {qty_approved} units at {src_h.code}.",
                    "timestamp": (req_dt + timedelta(hours=1)).isoformat(),
                }
            )
        if status_val in {"DISPATCHED", "COMPLETED"}:
            hist.append(
                {
                    "status": "DISPATCHED",
                    "actor_email": appr_email,
                    "actor_role": UserRole.HOSPITAL_ADMIN.value,
                    "note": f"Dispatched {qty_dispatched} units via regional medical courier (~{transit_hrs}h).",
                    "timestamp": (req_dt + timedelta(hours=2)).isoformat(),
                }
            )
        if status_val == "COMPLETED":
            hist.append(
                {
                    "status": "RECEIVED",
                    "actor_email": req_email,
                    "actor_role": UserRole.HOSPITAL_ADMIN.value,
                    "note": f"Confirmed receipt of {qty_received} units into {dst_h.code} Central Pharmacy.",
                    "timestamp": (req_dt + timedelta(hours=5)).isoformat(),
                }
            )
            hist.append(
                {
                    "status": "COMPLETED",
                    "actor_email": req_email,
                    "actor_role": UserRole.HOSPITAL_ADMIN.value,
                    "note": "Transfer reconciled and closed.",
                    "timestamp": (req_dt + timedelta(hours=6)).isoformat(),
                }
            )

        db.add(
            TransferRequest(
                transfer_code=f"TRF-2026-{300 + idx:04d}",
                source_hospital_id=src_h.id,
                destination_hospital_id=dst_h.id,
                source_department_id=src_batch.department_id if src_batch else None,
                destination_department_id=dest_pharm.id if dest_pharm else None,
                medicine_id=med.id,
                batch_id=src_batch.id if src_batch else None,
                quantity_requested=qty,
                quantity_approved=qty_approved,
                quantity_reserved=qty_reserved,
                quantity_dispatched=qty_dispatched,
                quantity_received=qty_received,
                status=status_val,
                urgency=urgency,
                distance_km=dist_km,
                estimated_transit_hours=transit_hrs,
                transport_cost_usd=cost_usd,
                cold_chain_required=cold_chain,
                donor_expiry_date=src_batch.expiry_date if src_batch else None,
                requested_by_email=req_email,
                approved_by_email=appr_email if qty_approved > 0 else None,
                dispatched_by_email=appr_email if qty_dispatched > 0 else None,
                received_by_email=req_email if qty_received > 0 else None,
                requested_at=req_dt,
                updated_at=req_dt + timedelta(hours=2),
                reason=transfer_reasons[idx % len(transfer_reasons)],
                status_history_json=_json.dumps(hist),
            )
        )
    db.flush()

    # 9. Initial Audit Logs
    seed_audit_events = [
        ("SYSTEM_SEED", "database", "vitalmesh-v2", "Seeded 6 hospitals, 6 departments/hospital (Central Pharmacy, Cardiology, Emergency, ICU, OPD 1, OPD 2), 30 medicines, FEFO batches & 90-day consumption."),
        ("INVENTORY_AUDIT", "inventory_batch", "FEFO-CYCLE", "Verified FEFO lot ordering and per-department safety stock policies."),
        ("PO_SUBMITTED", "purchase_order", "PO-2026-0105", "Submitted expedited replenishment order for critical-tier vasopressor inventory."),
        ("TRANSFER_REVIEW", "transfer_request", "TRF-2026-0301", "Evaluated inter-hospital transit distance and cold-chain courier availability."),
        ("RBAC_POLICY_SYNC", "authorization", "RBAC-V2", "Verified hospital-scoped data isolation and inventory write permissions."),
    ]
    for h_idx, hosp in enumerate(hospitals):
        actor_email = hospital_admin_email.get(hosp.id, "ops.director@network.vitalmesh.org")
        for e_idx, (action, res_type, res_id, details) in enumerate(seed_audit_events):
            db.add(
                AuditLog(
                    hospital_id=hosp.id,
                    actor_email=actor_email,
                    actor_role=UserRole.HOSPITAL_ADMIN.value,
                    action=action,
                    resource_type=res_type,
                    resource_id=f"{hosp.code}:{res_id}",
                    status="SUCCESS",
                    details=details,
                    created_at=now_utc - timedelta(hours=(h_idx * 4 + e_idx * 6 + 1)),
                )
            )

    db.commit()
    cache_service.invalidate_all()

    return {
        "hospitals": len(hospitals),
        "departments": len(all_departments),
        "medicines": len(medicines),
        "suppliers": len(suppliers),
        "department_safety_stocks": len(safety_stocks_to_create),
        "inventory_batches": len(batches_to_create),
        "daily_consumption_records": len(consumption_rows),
        "purchase_orders": po_counter - 100,
        "transfer_requests": len(transfer_pairs),
        "users": len(users),
    }
