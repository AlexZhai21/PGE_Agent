"""Reviewed engineering inputs shared by the project and provider contracts."""
from datetime import date
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .common import Record


class StaffResource(Record):
    role: str
    count: int = Field(ge=0)
    fraction_fte: float = Field(ge=0, le=1)
    available_from: date | None = None
    available_until: date | None = None
    independent_qc: bool | None = None
    parallel_work_allowed: bool | None = None

    @model_validator(mode="after")
    def check_availability(self):
        if self.available_from and self.available_until and self.available_from > self.available_until:
            raise ValueError("Staff availability dates are reversed.")
        return self


class ConductorCandidate(Record):
    candidate_id: str
    seasonal_ampacity: dict[str, Annotated[float, Field(ge=0)]] = Field(default_factory=dict)
    cost_per_foot: float | None = Field(default=None, ge=0)
    structure_modifications: dict[str, Annotated[int, Field(ge=0)]] = Field(default_factory=dict)
    modification_unit_costs: dict[str, Annotated[float, Field(ge=0)]] = Field(default_factory=dict)
    other_cost: float | None = Field(default=None, ge=0)


class ConductorInputs(Record):
    season: str | None = None
    required_ampacity: float | None = Field(default=None, gt=0)
    screening_answers: dict[str, Literal["yes", "no", "unknown", "na"]] = Field(default_factory=dict)
    candidates: list[ConductorCandidate] = Field(default_factory=list, max_length=3)
    selected_candidate_id: str | None = None


class EngineerRisk(Record):
    category: str = ""
    description: str = Field(min_length=1)
    likelihood: str = ""
    impact: str = ""
    mitigation: str = ""
    action: str = ""
    status: str = ""
