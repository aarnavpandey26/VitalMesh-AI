from pydantic import BaseModel, Field


class WhatIfSimulationRequest(BaseModel):
    demand_increase_pct: int = Field(default=0, ge=0, le=200)
    supplier_delay_days: int = Field(default=0, ge=0, le=14)
    unavailable_donor_hospital_ids: list[int] = Field(default_factory=list)
    simulate_transfer_rejection: bool = False
    horizon_days: int = Field(default=30, ge=7, le=30)


class SimulatedMedicineImpact(BaseModel):
    medicine_id: int
    medicine_name: str
    strength: str
    criticality: str
    baseline_days_of_supply: float | None
    simulated_days_of_supply: float | None
    baseline_risk_level: str
    simulated_risk_level: str
    baseline_shortfall_units: int
    simulated_shortfall_units: int
    recoverable_via_intervention_units: int
    residual_unmet_units: int
    estimated_emergency_procurement_usd: float


class SimulationOutcomeSnapshot(BaseModel):
    stockouts_predicted: int
    critical_alerts: int
    high_risk_alerts: int
    total_shortfall_units: int
    estimated_procurement_cost_usd: float


class WhatIfSimulationResponse(BaseModel):
    hospital_code: str
    hospital_name: str
    outcome_classification: str = "SIMULATED"
    live_inventory_modified: bool = False
    scenario_summary: str
    demand_increase_pct: int
    supplier_delay_days: int
    unavailable_donor_hospital_codes: list[str]
    simulate_transfer_rejection: bool
    horizon_days: int
    baseline: SimulationOutcomeSnapshot
    simulated_no_intervention: SimulationOutcomeSnapshot
    simulated_with_intervention: SimulationOutcomeSnapshot
    shortages_prevented_by_intervention: int
    units_covered_by_intervention: int
    most_impacted_medicines: list[SimulatedMedicineImpact]
