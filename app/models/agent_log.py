"""Agent Activity Log models for autonomous multi-agent observability."""

from datetime import datetime, timezone
from enum import Enum
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class AgentName(str, Enum):
    """Identifiers for the orchestrator and the five worker agents."""

    ORCHESTRATOR = "Orchestrator"
    INTAKE = "Intake Agent"
    MATCHING = "Matching Agent"
    VERIFICATION = "Verification Agent"
    NOTIFICATION = "Notification Agent"
    RECOVERY = "Recovery Coordinator Agent"


class AgentLogEntry(BaseModel):
    """Structured activity entry displayed on the Agent Activity Log page."""

    id: str = Field(default_factory=lambda: f"log_{uuid4().hex[:12]}")
    agent: AgentName
    action: str
    summary: str
    item_id: Optional[str] = None
    match_id: Optional[str] = None
    mode: str = Field(default="system")  # gemini | fallback | system
    metadata: dict = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
