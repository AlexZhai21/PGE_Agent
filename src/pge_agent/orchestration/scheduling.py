"""Send Group 3 proposals to Group 2 for calculation and deterministic validation."""

from ..contracts.group2 import ScheduleRequest, ValidationRequest, digest
from ..planning.planner import propose
from .context import _provider_call
from .state import PlanningAttempt


def propose_plan(checkpoint):
    proposal, planner, version, fallback = propose(checkpoint, repair=bool(checkpoint.planning_attempts))
    proposal_id = digest(proposal)
    if any(previous.proposal_sha256 == proposal_id for previous in checkpoint.planning_attempts):
        checkpoint.diagnostics.append("The planner repeated a proposal. Engineering validation remains unresolved.")
        checkpoint.planning_stalled = True
        return
    checkpoint.proposal = proposal
    checkpoint.planning_attempts.append(PlanningAttempt(
        planner=planner, prompt_sha256=version, proposal_sha256=proposal_id, fallback=fallback
    ))
    checkpoint.results.schedule = None
    checkpoint.results.validation = None


def _schedule_request(checkpoint):
    results = checkpoint.results
    return ScheduleRequest(
        project=checkpoint.project, as_of=checkpoint.as_of, rules=results.rules,
        hours=results.hours, guardrails=results.guardrails, materials=results.material,
        conductor=results.conductor, proposal=checkpoint.proposal,
    )


def calculate_schedule(checkpoint, client):
    checkpoint.results.schedule = _provider_call(
        checkpoint, client, "calculate_schedule", _schedule_request(checkpoint)
    )


def validate_plan(checkpoint, client):
    request = ValidationRequest(
        **_schedule_request(checkpoint).model_dump(), schedule=checkpoint.results.schedule
    )
    checkpoint.results.validation = _provider_call(checkpoint, client, "validate_forecast", request)


def schedule_route(state):
    session = state["session"]
    result = session["results"]["schedule"]
    if result and result["data"] is not None and not any(f["severity"] == "blocker" for f in result["findings"]):
        return "N14"
    return _finding_route(session, result)


def validation_route(state):
    session = state["session"]
    return _finding_route(session, session["results"]["validation"])


def _finding_route(session, result):
    if result is None:
        return "N15"
    blockers = [finding for finding in result["findings"] if finding["severity"] == "blocker"]
    if not blockers:
        return "N15"
    if all(finding["recoverable_by_agent"] for finding in blockers):
        return "N12" if len(session["planning_attempts"]) < 3 else "N15"
    return "N07"
