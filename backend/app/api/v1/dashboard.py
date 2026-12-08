from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import ActiveSession, require_permission
from app.core.database import get_db
from app.schemas.dashboard import DashboardOverviewResponse
from app.services import dashboard_service

router = APIRouter(prefix="/dashboard", tags=["Overview & Telemetry"])


@router.get("/overview", response_model=DashboardOverviewResponse)
def get_dashboard_overview(
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> DashboardOverviewResponse:
    """Return concise executive summaries for the VitalMesh AI Overview homepage."""
    return dashboard_service.build_dashboard_overview(db, session)
