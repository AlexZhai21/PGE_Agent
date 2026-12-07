"""Allow an engineer to correct only the inputs implicated by an early blocker."""

from datetime import datetime, timezone

from langgraph.graph import END
from langgraph.types import interrupt

from ..contracts.engineering_inputs import ConductorInputs
from ..intake import track_corrections
from .review import EDITABLE_FIELDS, revised_project
from .state import ReviewSubmission
from .state import (
    BlockerPrompt,
    BlockerSubmission,
    ProcurementPatch,
    RevisionEvent,
    SessionCheckpoint,
    SessionProject,
    StartConfirmation,
)

OPERATIONS = ("rules", "material", "conductor", "hours", "guardrails", "schedule", "validation")


def make_blocker_prompt(checkpoint):
    findings = [
        finding for operation in OPERATIONS
        if (result := getattr(checkpoint.results, operation)) is not None
        for finding in result.findings if finding.severity == "blocker"
    ]
    can_change_start = any("construction_start" in finding.affected_fields for finding in findings)
    allowed = EDITABLE_FIELDS - {"materials", "construction_start", "conductor"}
    fields_named = {field for finding in findings for field in finding.affected_fields}
    paths = fields_named & allowed
    conductor_paths = {f"conductor.{field}" for field in ConductorInputs.model_fields if field != "schema_version"}
    paths.update(conductor_paths if "conductor" in fields_named else conductor_paths & fields_named)
    material_fields = {}
    for index, row in enumerate(checkpoint.project.materials):
        material_id = row.material_id or f"legacy-material-{index + 1}"
        fields = set()
        for finding in findings:
            if finding.affected_material_ids and material_id not in finding.affected_material_ids:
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
        editable_paths=sorted(paths), can_change_start=can_change_start, material_fields=material_fields,
    )


def revise_blocker(checkpoint, prompt, submission):
    before = checkpoint.project.model_dump(mode="json")
    after = checkpoint.project.model_dump(mode="json")
    now = datetime.now(timezone.utc)
    confirmations = checkpoint.confirmations.model_copy(deep=True)
    if submission.action != "correct" and (submission.changes or submission.materials or submission.construction_start):
        raise ValueError("Corrections require the correct action.")
    if submission.changes.keys() - set(prompt.editable_paths):
        raise ValueError("An input is outside the scope of this blocker.")
    project_changes = {}
    for path, value in submission.changes.items():
        if path.startswith("conductor."):
            conductor = project_changes.setdefault("conductor", dict(before["conductor"] or {}))
            conductor[path.split(".", 1)[1]] = value
        else:
            project_changes[path] = value
    if project_changes:
        reviewed = revised_project(checkpoint, ReviewSubmission(
            **submission.model_dump(include={"reason","actor","submission_id","expected_revision","interrupt_id","confirm_count","confirm_interface"}),
            action="revise", changes=project_changes,
        ))
        after = reviewed.project.model_dump(mode="json")
        confirmations = reviewed.confirmations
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
    if not changes and submission.action == "correct":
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
    if submission.action == "save_diagnostic":
        return SessionCheckpoint.model_validate({
            **checkpoint.model_dump(mode="json"), "revision": revision.revision,
            "parent_revision": revision.parent_revision, "revisions": [*checkpoint.revisions, revision],
            "diagnostics": [*checkpoint.diagnostics, submission.reason], "blocked_diagnostic": True,
        })
    reviewed_project = SessionProject.model_validate(after)
    return SessionCheckpoint.model_validate({
        **checkpoint.model_dump(mode="json"),
        "project": reviewed_project,
        "evidence": track_corrections(checkpoint.project, reviewed_project, checkpoint.evidence, submission.reason),
        "confirmations": confirmations,
        "revision": revision.revision,
        "parent_revision": revision.parent_revision,
        "revisions": [*checkpoint.revisions, revision],
    })


def pause_for_blocker(state):
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    prompt = make_blocker_prompt(checkpoint)
    submission = BlockerSubmission.model_validate(interrupt(prompt.model_dump(mode="json")))
    return {"blocker_action": submission.model_dump(mode="json", exclude_unset=True)}


def apply_blocker(state):
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    updated = revise_blocker(checkpoint, make_blocker_prompt(checkpoint), BlockerSubmission.model_validate(state["blocker_action"]))
    return {"session": updated.model_dump(mode="json"), "blocker_action": None}


def next_operation(state, key, next_node):
    result = state["session"]["results"][key]
    if result is None:
        return END
    if any(finding["severity"] == "blocker" for finding in result["findings"]):
        return "N07"
    if key == "rules" and result["data"] is None:
        return END
    return next_node
