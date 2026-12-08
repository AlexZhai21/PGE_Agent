from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from ..models import MaterialInput, ProjectRecord


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Material(MaterialInput):
    name: str = Field(min_length=1)
    supplier: str = ""
    specification: str = ""
    strands: int | None = Field(None, gt=0)
    status: Literal["unknown", "not ordered", "ordered", "reserved", "in stock"] = (
        "unknown"
    )
    lead_source: str = ""
    lead_as_of: date | None = None
    order_date: date | None = None
    earliest_initiation: date | None = None
    delivery: date | None = None
    commitment: str = ""


class Option(Input):
    name: str = Field(min_length=1)
    wire_length_ft: float | None = Field(None, gt=0)
    structures: dict[str, int] | None = None
    costs: dict[str, float] | None = None

    @model_validator(mode="after")
    def nonnegative(self):
        for values in (self.structures, self.costs):
            if values and any(x < 0 for x in values.values()):
                raise ValueError("Quantities and costs must be nonnegative.")
        return self


class ConductorAllowance(Input):
    locations: int = Field(ge=0)
    hours_per_location: float = Field(ge=0)
    basis: str = Field(min_length=1, pattern=r"\S")


class AssessmentInputs(Input):
    applicable: bool | None = None
    current_material: str = ""
    season: Literal["summer", "winter"] | None = None
    amps: float | None = Field(None, gt=0)
    prescreen: Literal["yes", "no"] | None = None
    answers: dict[str, Literal["yes", "no", "na"]] = Field(default_factory=dict)
    override: Literal["go", "no_go"] | None = None
    reason: str = ""
    workbook_geometry: bool = False
    options: list[Option] = Field(default_factory=list)
    selected: str | None = None
    allowance: ConductorAllowance | None = None

    @model_validator(mode="after")
    def reviewed_screen(self):
        if self.override and not self.reason.strip():
            raise ValueError("Record the engineering reason for overriding the screen.")
        if set(self.answers) - {str(i) for i in range(10, 23)}:
            raise ValueError("Unknown workbook screening question.")
        if len({x.name.casefold() for x in self.options}) != len(self.options):
            raise ValueError("Choose distinct candidate specifications.")
        return self


class WorkloadRange(Input):
    low: float | None = Field(None, ge=0)
    high: float | None = Field(None, ge=0)
    confidence: str = ""
    basis: str = Field(min_length=1, pattern=r"\S")

    @model_validator(mode="after")
    def check_range(self):
        if (self.low is None) != (self.high is None):
            raise ValueError("Supply both bounds of the project-wide hours estimate.")
        if self.low is None and not self.confidence.strip():
            raise ValueError(
                "Supply a reviewed range or confidence assessment and its basis."
            )
        if self.low is not None and self.low > self.high:
            raise ValueError(
                "The low hours estimate must not exceed the high estimate."
            )
        return self


DesignPhase = Literal["30%", "60%"]
DesignPreference = Literal["target", "continue"] | date


class ForecastProject(ProjectRecord):
    design_preferences: dict[DesignPhase, DesignPreference] = Field(
        default_factory=dict
    )
    workload_range: WorkloadRange | None = None
    interface_complexity: str | None = None
    outage_phases: str | None = None
    construction_finish: date | None = None
    ice_cost_usd: float | None = Field(None, ge=0)
    ice_basis: str = ""
    available_engineering_hours: float | None = Field(None, ge=0)
    transmission_scope_confirmed: bool = False
    materials: list[Material] = Field(default_factory=list)
    interface_confirmed: bool = False
    material_scope_confirmed: bool = False
    conductor: AssessmentInputs = Field(default_factory=AssessmentInputs)
    engineers: int | None = Field(None, ge=0)
    reviewers: int | None = Field(None, ge=0)
    engineering_allocation: float = Field(1, gt=0, le=1)
    qc_allocation: float = Field(1, gt=0, le=1)
    available_from: date | None = None
    holidays: list[date] | None = None
    phase_hours: dict[str, float] | None = None
    hour_adjustments: dict[str, float] = Field(default_factory=dict)
    adjustment_basis: str = ""
    permitting_deadline: date | None = None
    reviewed_design_deadlines: dict[Literal["30%", "60%"], date] = Field(
        default_factory=dict
    )
    design_deadline_basis: str = ""

    @model_validator(mode="after")
    def validate_reviewed(self):
        if (
            self.confirmed_start
            and self.construction_finish
            and self.construction_finish < self.confirmed_start
        ):
            raise ValueError(
                "Construction finish precedes the confirmed construction start."
            )
        if self.reviewed_design_deadlines:
            if not self.design_deadline_basis.strip():
                raise ValueError(
                    "Record the engineering basis for the project-specific design deadlines."
                )
            early, late = (
                self.reviewed_design_deadlines.get(k) for k in ("30%", "60%")
            )
            if early and late and early > late:
                raise ValueError(
                    "The 30% deadline must precede or coincide with the 60% deadline."
                )
            if (
                self.confirmed_start
                and max(self.reviewed_design_deadlines.values()) > self.confirmed_start
            ):
                raise ValueError(
                    "Review design deadlines after the requested construction start."
                )
        if self.ice_cost_usd is not None and not self.ice_basis.strip():
            raise ValueError(
                "Include the source and outage scenario for the ICE estimate."
            )
        names = [x.name.casefold() for x in self.materials]
        if len(set(names)) != len(names):
            raise ValueError("Each material needs a distinct name.")
        allowance = self.conductor.allowance
        if allowance:
            if not self.conductor.selected or not any(
                k in self.conductor.selected.upper().split() for k in ("ACCC", "ACCR")
            ):
                raise ValueError(
                    "Approve an advanced conductor before applying a conductor allowance."
                )
            if (
                self.affected_locations is None
                or allowance.locations > self.affected_locations
            ):
                raise ValueError(
                    "Review the conductor allowance against the affected location count."
                )
        if self.hour_adjustments and (
            not self.adjustment_basis.strip()
            or any(v < 0 for v in self.hour_adjustments.values())
        ):
            raise ValueError(
                "Enter nonnegative adjustments and their engineering basis."
            )
        if self.phase_hours and any(v < 0 for v in self.phase_hours.values()):
            raise ValueError("Phase hours must be nonnegative.")
        return self
