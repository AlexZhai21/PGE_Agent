"""Group 3 proposal sent to Group 2 scheduling and validation."""
from datetime import date
from typing import Annotated

from pydantic import Field

from .common import Amount, Wire
from .engineering_inputs import StaffResource


class ProposedTask(Wire):
    task_id: str
    phase: str
    role: str | None = None
    prerequisites: list[str] = Field(default_factory=list)


class PlanningProposal(Wire):
    tasks: list[ProposedTask]
    rationale: str
    phase_shares: dict[str, Annotated[float, Field(ge=0, le=1)]] | None = None
    phase_hours: dict[str, Amount] | None = None
    staffing: list[StaffResource] = Field(default_factory=list)
    proposed_dates: dict[str, date] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
