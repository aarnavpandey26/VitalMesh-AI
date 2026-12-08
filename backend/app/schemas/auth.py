from datetime import datetime

from pydantic import BaseModel, ConfigDict


class HospitalBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    tier: str
    city: str
    state: str
    region: str
    bed_capacity: int
    is_cold_chain_hub: bool


class DepartmentBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str


class DemoAccountRead(BaseModel):
    id: int
    email: str
    full_name: str
    title: str
    role: str
    hospital: HospitalBrief | None = None
    assigned_hospitals: list[HospitalBrief] = []
    assigned_department: DepartmentBrief | None = None
    permissions: list[str]


class SwitchAccountRequest(BaseModel):
    user_id: int
    target_hospital_id: int | None = None


class SessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime
    user: DemoAccountRead
    active_hospital: HospitalBrief
    assigned_hospitals: list[HospitalBrief] = []
    assigned_department: DepartmentBrief | None = None
    can_switch_hospitals: bool
    is_demo_session: bool = False
