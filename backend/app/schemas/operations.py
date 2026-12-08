from datetime import date, datetime

from pydantic import BaseModel


class PurchaseOrderRead(BaseModel):
    id: int
    po_number: str
    hospital_id: int
    hospital_name: str
    supplier_id: int
    supplier_name: str
    medicine_id: int
    medicine_name: str
    criticality: str
    quantity_ordered: int
    unit_cost_usd: float
    total_cost_usd: float
    status: str
    priority: str
    ordered_at: datetime
    expected_delivery_date: date
    actual_delivery_date: date | None
    distance_km: float
    lead_time_days: int
    created_by_email: str
    notes: str | None


class TransferRequestRead(BaseModel):
    id: int
    transfer_code: str
    source_hospital_id: int
    source_hospital_code: str
    source_hospital_name: str
    destination_hospital_id: int
    destination_hospital_code: str
    destination_hospital_name: str
    direction_for_active_hospital: str
    medicine_id: int
    medicine_name: str
    criticality: str
    quantity_requested: int
    status: str
    urgency: str
    distance_km: float
    estimated_transit_hours: float
    requested_by_email: str
    approved_by_email: str | None
    requested_at: datetime
    updated_at: datetime
    reason: str


class AuditLogRead(BaseModel):
    id: int
    hospital_id: int | None
    hospital_code: str | None
    actor_email: str
    actor_role: str
    action: str
    resource_type: str
    resource_id: str
    status: str
    details: str
    created_at: datetime
