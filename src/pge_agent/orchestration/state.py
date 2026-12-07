"""Versioned data persisted by the forecast graph."""

from datetime import date, datetime
from typing import Annotated, Literal, NotRequired, TypedDict
from uuid import UUID

from pydantic import Field, JsonValue, StringConstraints, model_validator

from ..contracts.engineering_inputs import EngineerRisk
from ..contracts.common import EvidenceItem, Record
from ..contracts.group1 import HistoryResponse
from ..contracts.group2 import (
    ConductorAssessment,
    EngineeringHours,
    EngineeringProject,
    Finding,
    Guardrails,
    MaterialCheck,
    Result,
    RuleSnapshot,
    Schedule,
    Verdict,
)
from ..contracts.planning import PlanningProposal
from ..models import Risk

Actor = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
LocationCount = Annotated[int, Field(strict=True, gt=0)]
DocumentHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ConfirmedField = Literal["construction_start", "affected_locations", "project_type"]


class ConfirmedValue(Record):
    actor: Actor
    timestamp: datetime


class StartConfirmation(ConfirmedValue):
    value: date


class LocationConfirmation(ConfirmedValue):
    value: LocationCount


class Confirmations(Record):
    construction_start: StartConfirmation | None = None
    affected_locations: LocationConfirmation | None = None


class ProviderResults(Record):
    rules: Result[RuleSnapshot] | None = None
    material: Result[MaterialCheck] | None = None
    conductor: Result[ConductorAssessment] | None = None
    historical: HistoryResponse | None = None
    hours: Result[EngineeringHours] | None = None
    guardrails: Result[Guardrails] | None = None
    schedule: Result[Schedule] | None = None
    validation: Result[Verdict] | None = None


class RevisionEvent(Record):
    revision: int = Field(ge=2)
    parent_revision: int = Field(ge=1)
    submission_id: UUID
    actor: Actor
    timestamp: datetime
    changes: dict[str, tuple[JsonValue, JsonValue]]
    reason: str | None = None


class PlanningAttempt(Record):
    planner: str
    prompt_sha256: DocumentHash
    proposal_sha256: DocumentHash
    fallback: bool


class DraftReport(Record):
    revision: int
    run_id: str
    pdf: DocumentHash | None = None
    html: DocumentHash
    integrity_errors: list[str] | None = None
    json_sha256: DocumentHash


class Acceptance(Record):
    revision: int
    pdf: DocumentHash
    actor: Actor
    timestamp: datetime


class SessionProject(EngineeringProject):
    """Report-only review inputs outside the published provider request."""
    risk_register: list[EngineerRisk] = Field(default_factory=list)
    extra_context: str = ""
    idle_facility_removal: bool | None = None

    def input_identity(self):
        return EngineeringProject.model_validate(self.model_dump(include=set(EngineeringProject.model_fields))).input_identity()


class SessionCheckpoint(Record):
    session_id: UUID
    revision: int = Field(default=1, ge=1)
    parent_revision: int | None = Field(default=None, ge=1)
    source_project: SessionProject
    project: SessionProject
    document_hashes: list[DocumentHash] = Field(default_factory=list)
    aa_filename: str | None = None
    intake_warnings: list[str] = Field(default_factory=list)
    scope_status: Literal["pending", "unsupported", "confirmed"] = "pending"
    evidence: list[EvidenceItem] = Field(default_factory=list)
    confirmations: Confirmations = Field(default_factory=Confirmations)
    as_of: date
    rule_snapshot: RuleSnapshot | None = None
    results: ProviderResults = Field(default_factory=ProviderResults)
    proposal: PlanningProposal | None = None
    planning_attempts: list[PlanningAttempt] = Field(default_factory=list)
    planning_stalled: bool = False
    revisions: list[RevisionEvent] = Field(default_factory=list)
    demo: bool = False
    diagnostics: list[str] = Field(default_factory=list)
    blocked_diagnostic: bool = False
    context_ready: bool = False
    risks: list[Risk] = Field(default_factory=list)
    reliability_note: str | None = None
    draft_reports: list[DraftReport] = Field(default_factory=list)
    acceptance: Acceptance | None = None
    prior_acceptances: list[Acceptance] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_confirmations(self):
        start = self.confirmations.construction_start
        if start and start.value != self.project.construction_start:
            raise ValueError("Construction start confirmation must match the reviewed value.")
        if self.project.confirmed_start != (start.value if start else None):
            raise ValueError("The reviewed project's confirmed start must match the session confirmation.")
        locations = self.confirmations.affected_locations
        if locations and locations.value != self.project.affected_locations:
            raise ValueError("Affected-location confirmation must match the reviewed value.")
        return self


class ConfirmationPrompt(Record):
    kind: Literal["initial_confirmation"] = "initial_confirmation"
    revision: int
    allowed_fields: tuple[ConfirmedField, ...] = (
        "construction_start", "affected_locations"
    )
    construction_start: date | None
    affected_locations: int | None
    circuit_structures: int | None
    project_type: str


class ActiveInterrupt(ConfirmationPrompt):
    interrupt_id: str


class GuardedSubmission(Record):
    submission_id: UUID
    expected_revision: int = Field(strict=True, ge=1)
    interrupt_id: Annotated[str, StringConstraints(min_length=1)]
    actor: Actor


class ConfirmationSubmission(GuardedSubmission):
    construction_start: date
    affected_locations: LocationCount
    project_type: Actor | None = None


class BlockerPrompt(Record):
    kind: Literal["engineering_blocker"] = "engineering_blocker"
    revision: int
    findings: list[Finding]
    editable_paths: list[str] = Field(default_factory=list)
    can_change_start: bool = False
    material_fields: dict[str, list[str]] = Field(default_factory=dict)


class ActiveBlocker(BlockerPrompt):
    interrupt_id: str


class ProcurementPatch(Record):
    supplier: Actor | None = None
    lead_source: Actor | None = None
    lead_as_of: date | None = None
    lead_weeks: float | None = Field(default=None, ge=0)
    reserved: bool | None = None
    in_stock: bool | None = None
    actual_order: date | None = None
    planned_order: date | None = None
    confirmed_delivery: date | None = None


class BlockerSubmission(GuardedSubmission):
    action: Literal["correct", "recheck", "save_diagnostic"] = "correct"
    changes: dict[str, JsonValue] = Field(default_factory=dict)
    confirm_count: bool = False
    confirm_interface: bool = False
    reason: Actor
    construction_start: date | None = None
    confirm_construction_start: bool = False
    materials: dict[str, ProcurementPatch] = Field(default_factory=dict)


class ReviewPrompt(Record):
    kind: Literal["draft_review"] = "draft_review"
    revision: int
    report: DraftReport
    acceptance_allowed: bool


class ActiveReview(ReviewPrompt):
    interrupt_id: str


class ReviewSubmission(GuardedSubmission):
    action: Literal["revise", "recheck", "accept"]
    report_pdf_sha256: DocumentHash | None = None
    reason: Actor | None = None
    changes: dict[str, JsonValue] = Field(default_factory=dict)
    confirm_start: bool = False
    confirm_count: bool = False
    confirm_interface: bool = False


class SessionView(Record):
    recovery_note: str | None = None
    checkpoint: SessionCheckpoint
    status: Literal["awaiting_initial_confirmation", "awaiting_blocker_resolution", "awaiting_review", "finalized", "ready", "running", "unsupported_scope", "diagnostic", "error"]
    interrupt: ActiveInterrupt | ActiveBlocker | ActiveReview | None = None


class ForecastState(TypedDict):
    session: dict[str, JsonValue]
    blocker_action: NotRequired[dict[str, JsonValue] | None]
    review_action: NotRequired[dict[str, JsonValue] | None]
