"""Validate engineer changes and bind local acceptance to the reviewed PDF."""

from datetime import datetime, timezone

from langgraph.types import interrupt
from pydantic import TypeAdapter

from ..intake import track_corrections
from .reports import validation_state
from .state import (
    Acceptance,
    LocationConfirmation,
    LocationCount,
    ProviderResults,
    ReviewPrompt,
    ReviewSubmission,
    RevisionEvent,
    SessionCheckpoint,
    SessionProject,
    StartConfirmation,
)

EDITABLE_FIELDS = frozenset({
    "construction_start", "affected_locations", "interface", "complexity", "target_ifc",
    "materials", "conductor", "staff_resources", "proposed_milestones", "engineer_risks",
    "project_type", "project_name", "scope", "voltage_kv", "line_miles", "terrain", "hftd_tier", "stakeholders",
    "risk_register", "extra_context", "idle_facility_removal", "permitting", "outage_required", "contracted_engineering", "available_engineering_hours",
})


def review_prompt(checkpoint):
    report = checkpoint.draft_reports[-1]
    return ReviewPrompt(
        revision=checkpoint.revision, report=report,
        acceptance_allowed=(
            report.revision == checkpoint.revision and report.pdf is not None
            and report.integrity_errors == [] and validation_state(checkpoint) == "feasible"
        ),
    )


def revised_project(checkpoint, submission):
    confirming_work_type = (
        submission.confirm_interface and checkpoint.project.interface is not None
        and not checkpoint.project.interface_confirmed
    )
    recheck = submission.action == "recheck"
    if recheck and (submission.changes or confirming_work_type):
        raise ValueError("Submit input changes as a revision.")
    if not submission.reason or (not recheck and not submission.changes and not confirming_work_type):
        raise ValueError("Enter a reason and at least one changed forecast input.")
    if submission.changes.keys() - EDITABLE_FIELDS:
        raise ValueError("A forecast input is outside the engineer review form.")
    before = checkpoint.project.model_dump(mode="json")
    if "affected_locations" in submission.changes:
        TypeAdapter(LocationCount).validate_python(submission.changes["affected_locations"])
    project = SessionProject.model_validate({**before, **submission.changes})
    if project.project_type != checkpoint.project.project_type:
        from ..pilot import supports_line
        if not supports_line(project) or any(term in project.project_type.casefold() for term in ("substation", "mpac")):
            raise ValueError("Enter a supported transmission-line project type for this forecast.")
    confirmations = checkpoint.confirmations.model_copy(deep=True)
    now = datetime.now(timezone.utc)
    if project.construction_start != checkpoint.project.construction_start:
        if not submission.confirm_start or project.construction_start is None:
            raise ValueError("Explicitly confirm the new construction start.")
        project.confirmed_start = project.construction_start
        confirmations.construction_start = StartConfirmation(
            value=project.construction_start, actor=submission.actor, timestamp=now
        )
    if project.affected_locations != checkpoint.project.affected_locations:
        if not submission.confirm_count or not project.affected_locations:
            raise ValueError("Explicitly confirm a positive affected location count.")
        confirmations.affected_locations = LocationConfirmation(
            value=project.affected_locations, actor=submission.actor, timestamp=now
        )
    if project.interface != checkpoint.project.interface:
        if project.interface is not None and not submission.confirm_interface:
            raise ValueError("Explicitly confirm the new work type.")
        project.interface_confirmed = project.interface is not None
    elif confirming_work_type:
        project.interface_confirmed = True

    changes = {
        key: (before[key], value) for key, value in project.model_dump(mode="json").items()
        if before[key] != value
    }
    if not changes and not recheck:
        raise ValueError("Enter at least one changed value before recalculating.")
    event = RevisionEvent(
        revision=checkpoint.revision + 1, parent_revision=checkpoint.revision,
        actor=submission.actor, timestamp=now, reason=submission.reason,
        submission_id=submission.submission_id, changes=changes,
    )
    return SessionCheckpoint.model_validate({
        **checkpoint.model_dump(mode="json"),
        "revision": event.revision,
        "parent_revision": event.parent_revision,
        "project": project,
        "evidence": track_corrections(checkpoint.project, project, checkpoint.evidence, submission.reason),
        "confirmations": confirmations,
        "revisions": [*checkpoint.revisions, event],
    })


def validate_review(checkpoint, prompt, submission):
    if submission.action in {"revise", "recheck"}:
        revised_project(checkpoint, submission)
        return
    if submission.changes or (
        submission.confirm_interface and checkpoint.project.interface is not None
        and not checkpoint.project.interface_confirmed
    ):
        raise ValueError("Submit changes for recalculation before accepting a draft.")
    if not prompt.acceptance_allowed:
        raise ValueError("Resolve report integrity, engineering validation or PDF availability before accepting a draft.")
    if submission.report_pdf_sha256 != prompt.report.pdf:
        raise ValueError("The submitted report hash does not match the current draft.")


def pause_for_review(state):
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    prompt = review_prompt(checkpoint)
    submission = ReviewSubmission.model_validate(interrupt(prompt.model_dump(mode="json")))
    validate_review(checkpoint, prompt, submission)
    return {"review_action": submission.model_dump(mode="json")}


def apply_review(state):
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    submission = ReviewSubmission.model_validate(state["review_action"])
    updated = revised_project(checkpoint, submission)
    return {"session": updated.model_dump(mode="json"), "review_action": None}


def invalidate_derived(state):
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    checkpoint.results = ProviderResults()
    checkpoint.proposal = None
    checkpoint.planning_attempts = []
    checkpoint.planning_stalled = False
    checkpoint.diagnostics = []
    checkpoint.context_ready = False
    checkpoint.risks = []
    checkpoint.reliability_note = None
    return {"session": checkpoint.model_dump(mode="json")}


def finalize_report(state):
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    submission = ReviewSubmission.model_validate(state["review_action"])
    prompt = review_prompt(checkpoint)
    validate_review(checkpoint, prompt, submission)
    checkpoint.acceptance = Acceptance(
        revision=checkpoint.revision, pdf=prompt.report.pdf,
        actor=submission.actor, timestamp=datetime.now(timezone.utc),
    )
    return {"session": checkpoint.model_dump(mode="json"), "review_action": None}
