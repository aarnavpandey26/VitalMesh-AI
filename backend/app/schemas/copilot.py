from pydantic import BaseModel, Field


class CopilotMessageTurn(BaseModel):
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=2500)


class ExplainContext(BaseModel):
    recommendation_type: str = Field(
        ...,
        pattern="^(stockout|expiry|internal_transfer|external_exchange|procurement)$",
    )
    medicine_id: int | None = None
    medicine_name: str | None = None
    batch_id: int | None = None
    department_id: int | None = None
    transfer_id: int | None = None


class CopilotChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=1200)
    current_page: str = Field(default="/", max_length=120)
    history: list[CopilotMessageTurn] = Field(default_factory=list, max_length=16)
    explain_context: ExplainContext | None = None


class CopilotTable(BaseModel):
    title: str
    columns: list[str]
    rows: list[list[str]]


class CopilotActionLink(BaseModel):
    label: str
    route: str


class CopilotDataSource(BaseModel):
    tool_name: str
    summary: str
    retrieved_at: str


class CopilotKeyMetric(BaseModel):
    label: str
    value: str


class CopilotChatResponse(BaseModel):
    answer: str
    engine: str  # "gemini" | "deterministic_fallback" | "guardrail"
    model_used: str | None = None
    hospital_code: str
    hospital_name: str
    key_metrics: list[CopilotKeyMetric] = Field(default_factory=list)
    tables: list[CopilotTable] = Field(default_factory=list)
    recommended_actions: list[str] = Field(default_factory=list)
    page_links: list[CopilotActionLink] = Field(default_factory=list)
    data_sources: list[CopilotDataSource] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)
    timestamp: str


class CopilotSuggestionsResponse(BaseModel):
    current_page: str
    hospital_code: str
    suggestions: list[str]
    gemini_configured: bool
    model_name: str
