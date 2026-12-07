"""AA intake and engineer confirmation before engineering operations."""

from datetime import datetime, timezone

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from ..demo import NORTH_VALLEY_DEMO_SHA
from ..intake import DocumentParser, FactExtractor, apply_fact, autofill_candidates, track_corrections
from ..models import ProjectRecord
from ..pilot import supports_line
from ..storage import RunStore
from . import context
from .blockers import apply_blocker, next_operation, pause_for_blocker
from . import reports, review, scheduling
from .state import (
    ConfirmationPrompt,
    Confirmations,
    ConfirmationSubmission,
    ForecastState,
    LocationConfirmation,
    RevisionEvent,
    SessionCheckpoint,
    SessionProject,
    StartConfirmation,
)


def parse_aa(state: ForecastState, runs: RunStore) -> ForecastState:
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    if checkpoint.aa_filename is None or checkpoint.revision > 1:
        return state

    digest, = checkpoint.document_hashes
    data = (runs.root / "documents" / f"{digest}.pdf").read_bytes()
    document = DocumentParser().parse(data, checkpoint.aa_filename)
    if document.sha256 != digest:
        raise ValueError("Saved AA content does not match its checkpoint reference.")

    evidence = FactExtractor().extract(document)
    project = ProjectRecord()
    suggestions = evidence
    for candidate in autofill_candidates(project, suggestions):
        project, suggestions = apply_fact(project, suggestions, candidate.evidence_id)
    for fact in suggestions:
        if fact.field in ("construction_start", "affected_locations") and fact.status == "confirmed":
            fact.status = "proposed"
    project = SessionProject.model_validate(project.model_dump())

    return {"session": SessionCheckpoint.model_validate({
        **checkpoint.model_dump(mode="json"),
        "source_project": project,
        "project": project,
        "evidence": suggestions,
        "intake_warnings": document.warnings,
        "demo": digest == NORTH_VALLEY_DEMO_SHA,
    }).model_dump(mode="json")}


def validate_required_inputs(state: ForecastState) -> ForecastState:
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    kind = checkpoint.project.project_type.casefold()
    if "substation" in kind or "mpac" in kind:
        checkpoint.scope_status = "unsupported"
    elif (
        supports_line(checkpoint.project)
        and checkpoint.confirmations.construction_start
        and checkpoint.confirmations.affected_locations
    ):
        checkpoint.scope_status = "confirmed"
    else:
        checkpoint.scope_status = "pending"
    return {"session": checkpoint.model_dump(mode="json")}


def confirmation_route(state: ForecastState) -> str:
    return {"pending": "N03", "confirmed": "N04", "unsupported": END}[state["session"]["scope_status"]]


def validate_scope_submission(prompt: ConfirmationPrompt, submission: ConfirmationSubmission) -> None:
    if "project_type" in prompt.allowed_fields:
        if not submission.project_type or not supports_line(
            SessionProject(project_type=submission.project_type)
        ):
            raise ValueError("Enter a supported transmission-line project type.")
    elif submission.project_type is not None:
        raise ValueError("Project type is outside the fields allowed by this confirmation.")


def confirm_inputs(state: ForecastState) -> ForecastState:
    checkpoint = SessionCheckpoint.model_validate(state["session"])
    project = checkpoint.project
    fields = ("construction_start", "affected_locations")
    prompt = ConfirmationPrompt(
        revision=checkpoint.revision,
        allowed_fields=fields if supports_line(project) else (*fields, "project_type"),
        construction_start=project.construction_start,
        affected_locations=project.affected_locations,
        circuit_structures=project.circuit_structures,
        project_type=project.project_type,
    )
    submission = ConfirmationSubmission.model_validate(interrupt(prompt.model_dump(mode="json")))
    validate_scope_submission(prompt, submission)
    now = datetime.now(timezone.utc)
    confirmations = Confirmations(
        construction_start=StartConfirmation(
            value=submission.construction_start, actor=submission.actor, timestamp=now
        ),
        affected_locations=LocationConfirmation(
            value=submission.affected_locations, actor=submission.actor, timestamp=now
        ),
    )
    before = project.model_dump(mode="json")
    after = {
        **before,
        "construction_start": submission.construction_start.isoformat(),
        "confirmed_start": submission.construction_start.isoformat(),
        "affected_locations": submission.affected_locations,
        "project_type": submission.project_type or project.project_type,
    }
    revision = RevisionEvent(
        revision=checkpoint.revision + 1,
        parent_revision=checkpoint.revision,
        submission_id=submission.submission_id,
        actor=submission.actor,
        timestamp=now,
        changes={key: (before[key], new) for key, new in after.items() if before[key] != new},
    )
    reviewed = SessionProject.model_validate(after)
    evidence = track_corrections(project, reviewed, checkpoint.evidence, "Initial engineer confirmation")
    for fact in evidence:
        if fact.field in fields and fact.status == "proposed":
            fact.status = "confirmed" if str(fact.value) == str(after[fact.field]) else "superseded"
    updated = SessionCheckpoint.model_validate({
        **checkpoint.model_dump(mode="json"),
        "project": reviewed,
        "evidence": evidence,
        "confirmations": confirmations,
        "revision": revision.revision,
        "parent_revision": revision.parent_revision,
        "revisions": [*checkpoint.revisions, revision],
    })
    return {"session": updated.model_dump(mode="json")}


def build_graph(runs: RunStore, engineering=None, retriever=None):
    graph = StateGraph(ForecastState)
    engineering_node = context.engineering_nodes(engineering)
    graph.add_node("N01", lambda state: parse_aa(state, runs))
    graph.add_node("N02", validate_required_inputs)
    graph.add_node("N03", confirm_inputs)
    graph.add_node("N04", engineering_node(context.initialize_rules))
    graph.add_node("N05", engineering_node(context.check_materials))
    graph.add_node("N06", engineering_node(context.check_conductor))
    graph.add_node("N07", pause_for_blocker)
    graph.add_node("N08", context.context_node(lambda checkpoint: context.retrieve_history(checkpoint, retriever)))
    graph.add_node("N09", engineering_node(context.calculate_hours))
    graph.add_node("N10", engineering_node(context.calculate_guardrails))
    graph.add_node("N11", context.context_node(context.assemble_context))
    graph.add_node("N12", context.context_node(scheduling.propose_plan))
    graph.add_node("N13", engineering_node(scheduling.calculate_schedule))
    graph.add_node("N14", engineering_node(scheduling.validate_plan))
    graph.add_node("N15", context.context_node(reports.compile_risks))
    graph.add_node("N16", context.context_node(reports.record_reliability))
    graph.add_node("N17", context.context_node(lambda checkpoint: reports.save_draft(checkpoint, runs)))
    graph.add_node("N18", review.pause_for_review)
    graph.add_node("N19", lambda state: apply_blocker(state) if state.get("blocker_action") else review.apply_review(state))
    graph.add_node("N20", review.invalidate_derived)
    graph.add_node("N21", review.finalize_report)
    graph.add_edge(START, "N01")
    graph.add_edge("N01", "N02")
    graph.add_conditional_edges("N02", confirmation_route, {"N03": "N03", "N04": "N04", END: END})
    graph.add_edge("N03", "N02")
    graph.add_conditional_edges(
        "N04",
        lambda state: next_operation(state, "rules", "N05"),
        {"N05": "N05", "N07": "N07", END: END},
    )
    for source, key, target in (
        ("N05", "material", "N06"),
        ("N06", "conductor", "N08"),
        ("N09", "hours", "N10"),
        ("N10", "guardrails", "N11"),
    ):
        graph.add_conditional_edges(
            source, lambda state, key=key, target=target: next_operation(state, key, target),
            {target: target, "N07": "N07", END: END},
        )
    graph.add_edge("N07", "N19")
    graph.add_edge("N08", "N09")
    graph.add_conditional_edges(
        "N11", lambda state: bool(state["session"]["context_ready"]), {True: "N12", False: END}
    )
    graph.add_conditional_edges(
        "N12", lambda state: not state["session"]["planning_stalled"], {True: "N13", False: "N15"}
    )
    graph.add_conditional_edges(
        "N13", scheduling.schedule_route, {"N14": "N14", "N12": "N12", "N07": "N07", "N15": "N15"}
    )
    graph.add_conditional_edges(
        "N14", scheduling.validation_route, {"N12": "N12", "N07": "N07", "N15": "N15"}
    )
    graph.add_edge("N15", "N16")
    graph.add_edge("N16", "N17")
    graph.add_edge("N17", "N18")
    graph.add_conditional_edges(
        "N18", lambda state: state["review_action"]["action"], {"revise": "N19", "recheck": "N19", "accept": "N21"}
    )
    graph.add_conditional_edges("N19", lambda state: state["session"]["blocked_diagnostic"], {True: END, False: "N20"})
    graph.add_edge("N20", "N02")
    graph.add_edge("N21", END)
    return graph
