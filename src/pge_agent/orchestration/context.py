"""Load reviewed evidence and constraints through the existing team contracts."""

from functools import lru_cache

from ..contracts.group2 import EngineeringRequest, RuleRequest
from ..demo import NORTH_VALLEY_DEMO_SHA, PilotDemoRetriever
from ..models import MaterialInput, ProjectRecord
from ..providers.group1 import UnavailableRetriever, installed_retriever, validate_history
from ..providers.group2.client import ComponentError, installed_engineering
from .state import SessionCheckpoint


def _engineering_request(checkpoint):
    return EngineeringRequest(
        project=checkpoint.project, as_of=checkpoint.as_of, rules=checkpoint.results.rules
    )


def _provider_call(checkpoint, client, operation, request):
    try:
        result = client.call(operation, request)
        if result.demo and not checkpoint.demo:
            checkpoint.diagnostics.append(f"{operation} returned synthetic data for a live session.")
            return None
        return result
    except ComponentError as exc:
        checkpoint.diagnostics.append(f"{exc.operation} ({exc.kind}): {exc}")
        return None


def initialize_rules(checkpoint, client):
    result = _provider_call(
        checkpoint, client, "initialize_rules",
        RuleRequest(project=checkpoint.project, as_of=checkpoint.as_of),
    )
    checkpoint.results.rules = result
    if result is None:
        return
    if result.data is None:
        checkpoint.diagnostics.extend(result.limitations)
        return
    if checkpoint.rule_snapshot is not None and result.data != checkpoint.rule_snapshot:
        checkpoint.diagnostics.append("The provider returned a different rule snapshot. Review the policy version before continuing.")
        checkpoint.results.rules = None
        return
    checkpoint.rule_snapshot = result.data


def check_materials(checkpoint, client):
    checkpoint.results.material = _provider_call(
        checkpoint, client, "check_material_feasibility", _engineering_request(checkpoint)
    )


def check_conductor(checkpoint, client):
    # Let Group 2 determine applicability when the intake does not answer it.
    checkpoint.results.conductor = _provider_call(
        checkpoint, client, "assess_conductor", _engineering_request(checkpoint)
    )


def retrieve_history(checkpoint, retriever):
    project = checkpoint.project
    base = project.model_dump(mode="json", include=set(ProjectRecord.model_fields))
    # Group 1's published request does not include Group 2's procurement-only fields.
    base["materials"] = [
        row.model_dump(mode="json", include=set(MaterialInput.model_fields)) for row in project.materials
    ]
    reviewed = ProjectRecord.model_validate(base)
    try:
        if retriever is None:
            retriever = (
                PilotDemoRetriever()
                if checkpoint.demo and checkpoint.document_hashes == [NORTH_VALLEY_DEMO_SHA]
                else installed_retriever()
            )
        history = validate_history(reviewed, retriever.retrieve(reviewed))
        if history.status == "demo" and not checkpoint.demo:
            raise ValueError("Synthetic historical evidence requires a demonstration session.")
    except Exception as exc:
        checkpoint.diagnostics.append(f"Group 1 history could not be used ({type(exc).__name__}).")
        history = UnavailableRetriever().retrieve(reviewed)
    checkpoint.results.historical = history


def calculate_hours(checkpoint, client):
    result = _provider_call(
        checkpoint, client, "calculate_hours", _engineering_request(checkpoint)
    )
    if result and result.data and result.data.affected_locations != checkpoint.project.affected_locations:
        checkpoint.diagnostics.append("The hours response used a different affected-location count.")
        result = None
    checkpoint.results.hours = result


def calculate_guardrails(checkpoint, client):
    checkpoint.results.guardrails = _provider_call(
        checkpoint, client, "calculate_guardrails", _engineering_request(checkpoint)
    )


def assemble_context(checkpoint):
    # The adapters check identity and calculations. Keep all historical measurements
    # distinct from Group 2's engineering estimate and phase-independent constraints.
    results = checkpoint.results
    checkpoint.context_ready = all((
        results.rules and results.rules.data is not None,
        results.material is not None,
        results.historical is not None,
        results.hours and results.hours.data is not None,
        results.guardrails is not None,
    ))


def context_node(operation):
    def node(state):
        checkpoint = SessionCheckpoint.model_validate(state["session"])
        operation(checkpoint)
        return {"session": checkpoint.model_dump(mode="json")}

    return node


def engineering_nodes(client):
    @lru_cache(maxsize=1)
    def resolve():
        return installed_engineering() if client is None else client

    def wrap(operation):
        def node(checkpoint):
            try:
                engineering = resolve()
            except Exception as exc:
                checkpoint.diagnostics.append(f"Group 2 provider could not load ({type(exc).__name__}).")
                return
            operation(checkpoint, engineering)
        return context_node(node)

    return wrap
