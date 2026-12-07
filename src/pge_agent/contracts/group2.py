"""Proposed segmented Group 2 contract. Engineering arithmetic belongs to providers."""
import hashlib
import json
from datetime import date
from typing import Annotated, Generic, Literal, Protocol, TypeVar

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic.json_schema import models_json_schema

from ..models import Calculation, EvidenceItem, MaterialInput, ProjectRecord, fingerprint
from .common import Amount, Wire
from .planning import PlanningProposal
from .engineering_inputs import ConductorInputs, StaffResource


Operation = Literal["initialize_rules", "check_material_feasibility", "assess_conductor",
                    "calculate_hours", "calculate_guardrails", "calculate_schedule", "validate_forecast"]
Disposition = Literal["feasible", "infeasible", "unknown"]
Digest = Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


def digest(value: object) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()


class EngineeringMaterial(MaterialInput):
    material_id: str | None = None
    specification: str | None = None
    supplier: str | None = None
    unit: str | None = None
    lead_source: str | None = None
    lead_as_of: date | None = None
    reserved: bool | None = None
    in_stock: bool | None = None
    actual_order: date | None = None
    confirmed_delivery: date | None = None


class EngineeringProject(ProjectRecord):
    """Reviewed project for the segmented protocol, including engineering-only inputs."""
    staff_resources: list[StaffResource] = Field(default_factory=list)
    conductor: ConductorInputs | None = None
    interface_confirmed: bool = False
    materials: list[EngineeringMaterial] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_material_ids(self):
        ids = [row.material_id or f"legacy-material-{i + 1}" for i, row in enumerate(self.materials)]
        if len(ids) != len(set(ids)):
            raise ValueError("Each material needs a unique ID within the project.")
        return self

    def input_identity(self) -> str:
        # Keep the existing project fingerprint until a segmented-only input is supplied.
        base = self.model_dump(mode="json", include=set(ProjectRecord.model_fields))
        material_details = {}
        for index, material in enumerate(self.materials):
            base["materials"][index] = material.model_dump(mode="json", include=set(MaterialInput.model_fields))
            extra = material.model_dump(mode="json", exclude=set(MaterialInput.model_fields), exclude_none=True)
            if extra:
                material_details[str(index)] = extra
        base_id = fingerprint(ProjectRecord.model_validate(base))
        details = self.model_dump(mode="json", exclude=set(ProjectRecord.model_fields), exclude_defaults=True)
        if material_details:
            details["materials"] = material_details
        return digest({"project": base_id, "engineering": details}) if details else base_id


class Finding(Wire):
    id: str
    rule_id: str
    kind: Literal["missing_required", "infeasible", "guideline", "data_uncertainty", "invalid_proposal"]
    severity: Literal["blocker", "warning", "info"]
    message: str
    affected_fields: list[str] = Field(default_factory=list)
    affected_material_ids: list[str] = Field(default_factory=list)
    affected_milestones: list[str] = Field(default_factory=list)
    expected: str | None = None
    observed: str | None = None
    resolution_options: list[str] = Field(default_factory=list)
    calculation_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    recoverable_by_agent: bool = False


class RuleSnapshot(Wire):
    policy_id: str
    version: str
    source: str
    scope: str
    calendar: str | None = None
    lead_table_version: str | None = None
    rates_per_location: dict[str, Amount] = Field(default_factory=dict)
    design_offsets_weeks: dict[str, list[int]] = Field(default_factory=dict)
    design_anchor: str | None = None
    internal_reserve_days: int | None = Field(default=None, ge=0)
    material_advance_days: int | None = Field(default=None, ge=0)
    severities: dict[str, Literal["blocker", "warning", "info"]] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)


class MaterialTiming(Wire):
    material_id: str
    name: str
    supplier: str | None = None
    lead_weeks: Amount | None = None
    lead_source: str | None = None
    lead_as_of: date | None = None
    reserved: bool | None = None
    in_stock: bool | None = None
    planned_order: date | None = None
    actual_order: date | None = None
    need_by: date | None = None
    latest_order: date | None = None
    preferred_order: date | None = None
    estimated_delivery: date | None = None
    confirmed_delivery: date | None = None
    earliest_construction: date | None = None


class MaterialCheck(Wire):
    feasibility: Disposition
    materials: list[MaterialTiming]


class CandidateAssessment(Wire):
    candidate_id: str
    eligible: bool | None
    seasonal_ampacity: Amount | None = None
    total_cost: Amount | None = None
    normalized_cost: Amount | None = None
    rationale: str


class ConductorAssessment(Wire):
    applicable: bool | None
    screen: Literal["go", "no_go", "pending", "not_applicable"]
    score: int | None = None
    candidates: list[CandidateAssessment] = Field(default_factory=list)
    recommended_candidate: str | None = None
    missing_inputs: list[str] = Field(default_factory=list)
    procurement_implications: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_recommendation(self):
        if len({c.candidate_id for c in self.candidates}) != len(self.candidates):
            raise ValueError("Duplicate conductor candidate ID.")
        if self.recommended_candidate is not None:
            eligible = {c.candidate_id for c in self.candidates if c.eligible is True}
            if self.recommended_candidate not in eligible:
                raise ValueError("Recommendation requires an eligible candidate.")
        return self


class EngineeringHours(Wire):
    affected_locations: int = Field(gt=0)
    rate_per_location: Amount
    baseline: Amount
    expected: Amount
    labor_scope: str
    low: Amount | None = None
    high: Amount | None = None
    adders: dict[str, Amount] = Field(default_factory=dict)
    phase_hours: dict[str, Amount] = Field(default_factory=dict)
    role_hours: dict[str, Amount] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_range(self):
        if (self.low is not None and self.expected < self.low) or (self.high is not None and self.expected > self.high):
            raise ValueError("Expected hours are outside the supplied range.")
        return self


class Deadline(Wire):
    milestone_id: str
    requested: date | None = None
    latest: date | None = None
    internal_target: date | None = None
    anchor: str
    rule_id: str


class Guardrails(Wire):
    deadlines: list[Deadline]
    prerequisites: dict[str, list[str]] = Field(default_factory=dict)
    permitting_deadlines: dict[str, date] = Field(default_factory=dict)
    contracting_dependency: str | None = None


class ScheduledTask(Wire):
    task_id: str
    start: date
    finish: date
    workdays: Amount
    slack_workdays: float | None = None


class Schedule(Wire):
    kickoff: date | None = None
    tasks: list[ScheduledTask]
    milestones: dict[str, date] = Field(default_factory=dict)
    phase_hours: dict[str, Amount] = Field(default_factory=dict)
    capacity_hours_per_week: dict[str, Amount] = Field(default_factory=dict)
    staffing_basis: Literal["confirmed", "proposed", "unknown"] = "unknown"
    critical_drivers: list[str] = Field(default_factory=list)
    order_prerequisite: Disposition = "unknown"


class Verdict(Wire):
    feasibility: Disposition


class EngineeringEvidence(Wire):
    evidence_id: str
    origin: Literal["policy", "supplier", "engineering_record"]
    source_ref: str = Field(min_length=1)
    original_text: str = Field(min_length=1)


T = TypeVar("T", bound=Wire)


class Result(Wire, Generic[T]):
    schema_version: Literal["2.0"] = "2.0"
    operation: Operation
    provider_version: str
    input_fingerprint: Digest
    request_fingerprint: Digest
    as_of: date
    rule_version: str | None = None
    proposal_fingerprint: Digest | None = None
    status: Literal["available", "partial", "unavailable"]
    demo: bool = False
    data: T | None = None
    findings: list[Finding] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    evidence: list[EvidenceItem | EngineeringEvidence] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)
    numeric_refs: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_outcome(self):
        if self.status == "unavailable" and self.data is not None:
            raise ValueError("Unavailable capability cannot supply output data.")
        if self.status == "available" and self.data is None:
            raise ValueError("Available capability needs output data.")
        if self.status != "available" and not self.limitations:
            raise ValueError("Describe partial or unavailable coverage.")
        feasibility = getattr(self.data, "feasibility", None)
        blocked = any(item.severity == "blocker" for item in self.findings)
        if feasibility == "feasible" and (blocked or self.status != "available"):
            raise ValueError("A partial or blocked result cannot confirm feasibility.")
        if feasibility == "infeasible" and not any(f.kind == "infeasible" and f.severity == "blocker" for f in self.findings):
            raise ValueError("Infeasibility requires a hard engineering finding.")
        return self


class RuleRequest(Wire):
    schema_version: Literal["2.0"] = "2.0"
    project: EngineeringProject
    as_of: date

    @field_validator("project", mode="before")
    @classmethod
    def accept_legacy_project(cls, value):
        if isinstance(value, ProjectRecord) and not isinstance(value, EngineeringProject):
            return value.model_dump(mode="json")
        return value


class EngineeringRequest(RuleRequest):
    rules: Result[RuleSnapshot]


class ScheduleRequest(EngineeringRequest):
    hours: Result[EngineeringHours]
    guardrails: Result[Guardrails]
    materials: Result[MaterialCheck]
    conductor: Result[ConductorAssessment] | None = None
    proposal: PlanningProposal


class ValidationRequest(ScheduleRequest):
    schedule: Result[Schedule]


class EngineeringProvider(Protocol):
    def initialize_rules(self, request: RuleRequest) -> Result[RuleSnapshot]: ...
    def check_material_feasibility(self, request: EngineeringRequest) -> Result[MaterialCheck]: ...
    def assess_conductor(self, request: EngineeringRequest) -> Result[ConductorAssessment]: ...
    def calculate_hours(self, request: EngineeringRequest) -> Result[EngineeringHours]: ...
    def calculate_guardrails(self, request: EngineeringRequest) -> Result[Guardrails]: ...
    def calculate_schedule(self, request: ScheduleRequest) -> Result[Schedule]: ...
    def validate_forecast(self, request: ValidationRequest) -> Result[Verdict]: ...


OPERATIONS = {
    "initialize_rules": (RuleRequest, Result[RuleSnapshot]),
    "check_material_feasibility": (EngineeringRequest, Result[MaterialCheck]),
    "assess_conductor": (EngineeringRequest, Result[ConductorAssessment]),
    "calculate_hours": (EngineeringRequest, Result[EngineeringHours]),
    "calculate_guardrails": (EngineeringRequest, Result[Guardrails]),
    "calculate_schedule": (ScheduleRequest, Result[Schedule]),
    "validate_forecast": (ValidationRequest, Result[Verdict]),
}


def contract_schema():
    """JSON replay bundle schema with addressable request definitions for each operation."""
    types = dict.fromkeys(model for pair in OPERATIONS.values() for model in pair)
    references, schema = models_json_schema([(model, "validation") for model in types])
    schema.update(title="Group 2 segmented responses", type="object", additionalProperties=False,
        properties={op: {"allOf": [references[(response, "validation")],
                                   {"properties": {"operation": {"const": op}}}]}
                    for op, (_, response) in OPERATIONS.items()})
    schema["x-request-schemas"] = {op: references[(request, "validation")]
                                   for op, (request, _) in OPERATIONS.items()}
    return schema
