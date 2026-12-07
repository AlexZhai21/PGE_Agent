"""Allow an engineer to correct only the inputs implicated by an early blocker."""

from datetime import datetime, timezone

from langgraph.graph import END
from langgraph.types import interrupt

from ..contracts.group2 import EngineeringProject
from .state import (
    BlockerPrompt,
    BlockerSubmission,
    ProcurementPatch,
    ProviderResults,
    RevisionEvent,
    SessionCheckpoint,
    StartConfirmation,
)

OPERATIONS = ("material", "conductor", "hours", "guardrails", "schedule", "validation")


def make_blocker_prompt(checkpoint):
    findings = [
        finding for operation in OPERATIONS
        if (result := getattr(checkpoint.results, operation)) is not None
        for finding in result.findings if finding.severity == "blocker"
    ]
    can_change_start = any("construction_start" in finding.affected_fields for finding in findings)
    material_fields = {}
    for index, row in enumerate(checkpoint.project.materials):
        material_id = row.material_id or f"legacy-material-{index + 1}"
        fields = set()
        for finding in findings:
            if material_id not in finding.affected_material_ids:
                continue
            if "materials" in finding.affected_fields:
                fields.update(ProcurementPatch.model_fields.keys() - {"schema_version"})
            else:
                prefix = f"materials.{material_id}."
                fields.update(
                    field[len(prefix):] for field in finding.affected_fields
                    if field.startswith(prefix) and field[len(prefix):] in ProcurementPatch.model_fields
                    and field[len(prefix):] != "schema_version"
                )
        if fields:
            material_fields[material_id] = sorted(fields)
    return BlockerPrompt(
        revision=checkpoint.revision, findings=findings,
        can_change_start=can_change_start, material_fields=material_fields,
    )


def revise_blocker(checkpoint, prompt, submission):
    before = checkpoint.project.model_dump(mode="json")
    after = checkpoint.project.model_dump(mode="json")
    now = datetime.now(timezone.utc)
    confirmations = checkpoint.confirmations.model_copy(deep=True)
    if submission.construction_start is not None:
        if not prompt.can_change_start or not submission.confirm_construction_start:
            raise ValueError("A replacement construction start must be allowed and explicitly confirmed.")
        after["construction_start"] = submission.construction_start.isoformat()
        after["confirmed_start"] = after["construction_start"]
        confirmations.construction_start = StartConfirmation(
            actor=submission.actor, timestamp=now, value=submission.construction_start,
        )
    for index, row in enumerate(after["materials"]):
        material_id = row["material_id"] or f"legacy-material-{index + 1}"
        if material_id in submission.materials:
            patch = submission.materials[material_id].model_dump(
                mode="json", exclude_unset=True, exclude={"schema_version"}
            )
            if not set(patch) <= set(prompt.material_fields.get(material_id, [])):
                raise ValueError("A procurement field is outside the scope of this blocker.")
            row.update(patch)
    if not set(submission.materials) <= prompt.material_fields.keys():
        raise ValueError("A material is outside the scope of this blocker.")
    changes = {key: (before[key], value) for key, value in after.items() if before[key] != value}
    if not changes:
        raise ValueError("Enter at least one changed value before recalculating.")
    revision = RevisionEvent(
        revision=checkpoint.revision + 1,
        parent_revision=checkpoint.revision,
        submission_id=submission.submission_id,
        actor=submission.actor,
        timestamp=now,
        changes=changes,
        reason=submission.reason,
    )
    return SessionCheckpoint.model_validate({
        **checkpoint.model_dump(mode="json"),
        "project": EngineeringProject.model_validate(after),
        "confirmations": confirmations,
        "revision": revision.revision,
        "parent_revision": revision.parent_revision,
        "revisions": [*checkpoint.revisions, revision],
        "results": ProviderResults(),
        "proposal": None,
        "planning_attempts": [],
        "planning_stalled": False,
        "context_ready": False,
        "diagnostics": [],
    })


def pause_for_blocker(state):
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    prompt = make_blocker_prompt(checkpoint)
    submission = BlockerSubmission.model_validate(interrupt(prompt.model_dump(mode="json")))
    updated = revise_blocker(checkpoint, prompt, submission)
    return {"session": updated.model_dump(mode="json")}


def next_operation(state, key, next_node):
    result = state["session"]["results"][key]
    if result is None:
        return END
    if any(finding["severity"] == "blocker" for finding in result["findings"]):
        return "N07"
    return next_node
