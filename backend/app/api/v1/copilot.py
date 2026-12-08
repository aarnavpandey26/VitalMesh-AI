from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import ActiveSession, require_permission
from app.core.database import get_db
from app.core.rate_limit import rate_limit
from app.schemas.copilot import (
    CopilotChatRequest,
    CopilotChatResponse,
    CopilotSuggestionsResponse,
)
from app.services import copilot_service

router = APIRouter(prefix="/copilot", tags=["VitalMesh AI Copilot"])


@router.get("/suggestions", response_model=CopilotSuggestionsResponse)
def get_copilot_suggestions(
    current_page: str = Query(default="/", max_length=120),
    session: ActiveSession = Depends(require_permission("hospital:read")),
) -> CopilotSuggestionsResponse:
    """Return contextual suggested questions for the currently opened application page."""
    return copilot_service.get_contextual_suggestions(session, current_page)


@router.post(
    "/chat",
    response_model=CopilotChatResponse,
    dependencies=[Depends(rate_limit("copilot_chat", lambda s: s.rate_limit_copilot_per_minute))],
)
def post_copilot_chat(
    payload: CopilotChatRequest,
    session: ActiveSession = Depends(require_permission("inventory:read")),
    db: Session = Depends(get_db),
) -> CopilotChatResponse:
    """
    Hospital-scoped, strictly read-only VitalMesh AI Copilot endpoint.
    Uses Gemini function-calling with 13 read-only tools when configured,
    falling back seamlessly to the deterministic grounded engine on failure.
    """
    return copilot_service.handle_copilot_chat(db, session, payload)
