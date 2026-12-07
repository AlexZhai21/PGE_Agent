import json
from datetime import date
from pathlib import Path

import pytest

from pge_agent.adapters import JsonForecaster
from pge_agent.contracts.group2 import (OPERATIONS, ConductorAssessment, EngineeringMaterial, EngineeringProject,
                                       EngineeringRequest, PlanningProposal,
                                       RuleRequest, ScheduleRequest, ValidationRequest, Verdict, contract_schema)
from pge_agent.models import ProjectRecord, fingerprint
from pge_agent.providers.demo.group2 import DemoEngineeringProvider
from pge_agent.providers.group2 import ComponentError, EngineeringClient, JsonEngineeringProvider, installed_engineering
from pge_agent.providers.group2.client import result_for
from pge_agent.providers.group2.pilot import DecemberPilot


AS_OF = date(2026, 12, 6)
START = date(2027, 11, 18)
EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def reviewed(**changes):
    fields = dict(project_type="Transmission line", affected_locations=42, circuit_structures=110,
                  confirmed_start=START, construction_start=START, complexity="standard")
    return EngineeringProject(**(fields | changes))


def engineering(client, project):
    rules = client.call("initialize_rules", RuleRequest(project=project, as_of=AS_OF))
    return EngineeringRequest(project=project, as_of=AS_OF, rules=rules)


def planning(client, request):
    return ScheduleRequest(**request.model_dump(), hours=client.call("calculate_hours", request),
        guardrails=client.call("calculate_guardrails", request),
        materials=client.call("check_material_feasibility", request),
        proposal=PlanningProposal(tasks=[], rationale="Contract fixture"))


def demo(case="clear"):
    return EngineeringClient(DemoEngineeringProvider(case), allow_demo=True)


@pytest.mark.parametrize(("work_type", "confirmed", "expected"), [
    ("distribution", False, 504), ("transmission", True, 420),
    ("distribution", True, 672), ("distribution_fiber", True, 840)])
def test_location_hours_use_explicit_work_type(work_type, confirmed, expected):
    client = EngineeringClient(DecemberPilot())
    project = reviewed(interface=work_type, interface_confirmed=confirmed)
    original = client.call("calculate_hours", engineering(client, project))
    project.stakeholders = {"Fiber engineering": True}
    revised = client.call("calculate_hours", engineering(client, project))
    assert original.data == revised.data
    assert original.data.expected == expected
    assert original.input_fingerprint != revised.input_fingerprint
    assert original.numeric_refs["expected"] in {c.calculation_id for c in original.calculations}


def test_pilot_dates_warning_and_unknowns():
    client = EngineeringClient(DecemberPilot())
    material = EngineeringMaterial(material_id="frp", name="FRP", planned_order=date(2027, 1, 1), lead_weeks=30)
    request = engineering(client, reviewed(materials=[material]))
    result = client.call("check_material_feasibility", request)
    line = result.data.materials[0]
    assert result.status == "partial" and result.data.feasibility == "unknown"
    assert line.need_by == date(2027, 4, 22) and line.estimated_delivery > line.need_by
    assert line.reserved is None and line.earliest_construction is None
    assert result.findings[0].severity == "warning"
    guardrails = client.call("calculate_guardrails", request).data
    assert (guardrails.deadlines[0].latest - guardrails.deadlines[0].internal_target).days == 42
    material.lead_weeks = None
    request = engineering(client, reviewed(complexity="very_high", materials=[material]))
    assert client.call("calculate_guardrails", request).data.deadlines == []
    assert client.call("check_material_feasibility", request).data.materials[0].latest_order is None


@pytest.mark.parametrize("count", [0, None])
def test_missing_or_inapplicable_count_is_not_zero_hours(count):
    client = EngineeringClient(DecemberPilot())
    result = client.call("calculate_hours", engineering(client, reviewed(affected_locations=count)))
    assert result.data is None and result.findings[0].kind == "missing_required"


def test_rules_reject_substation_and_unsupported_calls_are_unavailable():
    client = EngineeringClient(DecemberPilot())
    assert client.call("initialize_rules", RuleRequest(project=reviewed(project_type="Substation"), as_of=AS_OF)).status == "unavailable"
    request = engineering(client, reviewed())
    plan = planning(client, request)
    schedule = client.call("calculate_schedule", plan)
    validation = ValidationRequest(**plan.model_dump(), schedule=schedule)
    for result in [client.call("assess_conductor", request), schedule, client.call("validate_forecast", validation)]:
        assert result.status == "unavailable" and result.data is None and result.limitations


@pytest.mark.parametrize(("case", "expected", "kind"), [
    ("clear", "feasible", None), ("blocked", "infeasible", "infeasible"),
    ("missing_reservation", "unknown", "missing_required")])
def test_all_seven_operations_and_material_dispositions(case, expected, kind):
    client = demo(case)
    request = engineering(client, reviewed(affected_locations=2))
    assert client.call("assess_conductor", request).data.screen == "not_applicable"
    plan = planning(client, request)
    schedule = client.call("calculate_schedule", plan)
    final = client.call("validate_forecast", ValidationRequest(**plan.model_dump(), schedule=schedule))
    assert final.data.feasibility == expected and final.demo
    assert schedule.proposal_fingerprint == final.proposal_fingerprint
    if kind:
        assert final.findings[0].kind == kind and final.findings[0].severity == "blocker"


def test_demo_and_production_replay_are_separate():
    request = RuleRequest(project=reviewed(), as_of=AS_OF)
    original = demo().call("initialize_rules", request)
    bundle = JsonEngineeringProvider(json.dumps({"initialize_rules": original.model_dump(mode="json")}))
    with pytest.raises(ComponentError, match="demo"):
        EngineeringClient(bundle).call("initialize_rules", request)
    assert EngineeringClient(bundle, allow_demo=True).call("initialize_rules", request) == original
    legacy = (EXAMPLES / "synthetic-forecast.json").read_text()
    assert JsonForecaster(legacy).forecast(request.project, None).schema_version == "1.0"
    with pytest.raises(ValueError, match="segmented"):
        JsonEngineeringProvider(legacy)


def test_stale_project_policy_date_and_proposal():
    client = demo()
    req = engineering(client, reviewed())
    for change in [{"project": reviewed(affected_locations=5)}, {"as_of": date(2026, 12, 10)}]:
        with pytest.raises(ComponentError) as error:
            client.call("calculate_hours", req.model_copy(update=change))
        assert error.value.kind == "invalid_request"
    plan = planning(client, req)
    schedule = client.call("calculate_schedule", plan)
    other_policy = req.rules.model_copy(update={"provider_version": "different-provider"})
    with pytest.raises(ComponentError, match="different operation"):
        client.call("calculate_schedule", plan.model_copy(update={"rules": other_policy}))
    changed = ValidationRequest(**(plan.model_dump() | {"proposal": PlanningProposal(tasks=[], rationale="Revised")}),
                                schedule=schedule)
    with pytest.raises(ComponentError) as error:
        client.call("validate_forecast", changed)
    assert error.value.kind == "invalid_request"


def test_provider_exception_malformed_response_and_unavailable_are_distinct():
    request = RuleRequest(project=reviewed(), as_of=AS_OF)

    class Failing:
        def initialize_rules(self, request):
            raise TimeoutError()

    with pytest.raises(ComponentError) as error:
        EngineeringClient(Failing()).call("initialize_rules", request)
    assert error.value.kind == "provider_error"
    invalid = JsonEngineeringProvider('{"initialize_rules": {"status": "available"}}')
    with pytest.raises(ComponentError) as error:
        EngineeringClient(invalid).call("initialize_rules", request)
    assert error.value.kind == "invalid_response"
    assert EngineeringClient(object()).call("initialize_rules", request).status == "unavailable"


def test_cannot_accept_unsupported_feasibility_or_uncited_hours():
    client = EngineeringClient(DecemberPilot())
    req = engineering(client, reviewed())
    plan = planning(client, req)
    validation = ValidationRequest(**plan.model_dump(), schedule=client.call("calculate_schedule", plan))
    verdict = result_for("validate_forecast", validation, "bad", status="available", data=Verdict(feasibility="feasible"))
    bundle = JsonEngineeringProvider(json.dumps({"validate_forecast": verdict.model_dump(mode="json")}))
    with pytest.raises(ComponentError, match="incomplete"):
        EngineeringClient(bundle).call("validate_forecast", validation)
    hours = plan.hours.model_dump(mode="json")
    hours["data"]["expected"] += 1
    bundle = JsonEngineeringProvider(json.dumps({"calculate_hours": hours}))
    with pytest.raises(ComponentError, match="value mismatch"):
        EngineeringClient(bundle).call("calculate_hours", req)


def test_new_inputs_change_identity_and_legacy_fingerprints_survive():
    project = ProjectRecord.model_validate_json((EXAMPLES / "synthetic-project.json").read_bytes())
    assert fingerprint(project) == json.loads((EXAMPLES / "synthetic-history.json").read_text())["input_fingerprint"]
    rule_request = RuleRequest(project=project, as_of=AS_OF)
    assert fingerprint(rule_request.project) == fingerprint(project)
    project = reviewed(materials=[EngineeringMaterial(name="FRP")])
    old_id = project.input_identity()
    project.materials[0].reserved = False
    assert project.input_identity() != old_id
    assert fingerprint(project) == project.input_identity()


def test_installed_provider_discovery_and_partial_capabilities(monkeypatch):
    from pge_agent.providers.group2 import client as module

    class Entry:
        def load(self):
            return DemoEngineeringProvider

    def discover(*, group, name):
        assert (group, name) == ("pge_agent.engineering_providers", "group2")
        return [Entry()]

    monkeypatch.setattr(module, "entry_points", discover)
    assert set(installed_engineering().supported_operations) == set(OPERATIONS)
    monkeypatch.setattr(module, "entry_points", lambda **query: [])
    assert set(installed_engineering().supported_operations) == {
        "initialize_rules", "calculate_hours", "calculate_guardrails", "check_material_feasibility"}


def test_all_segmented_responses_replay_as_json_round_trip():
    client = demo()
    req = engineering(client, reviewed(affected_locations=2))
    plan = planning(client, req)
    schedule = client.call("calculate_schedule", plan)
    final = ValidationRequest(**plan.model_dump(), schedule=schedule)
    requests = dict(initialize_rules=RuleRequest(project=req.project, as_of=AS_OF),
                    check_material_feasibility=req, assess_conductor=req, calculate_hours=req,
                    calculate_guardrails=req, calculate_schedule=plan, validate_forecast=final)
    responses = {op: client.call(op, args).model_dump(mode="json") for op, args in requests.items()}
    replay = EngineeringClient(JsonEngineeringProvider(json.dumps(responses)), allow_demo=True)
    for op, args in requests.items():
        assert replay.call(op, args.model_dump(mode="json")).model_dump(mode="json") == responses[op]


def test_conductor_recommendation_requires_eligibility():
    with pytest.raises(ValueError, match="eligible"):
        ConductorAssessment(applicable=True, screen="go", recommended_candidate="x",
            candidates=[dict(candidate_id="x", eligible=None, rationale="Missing ampacity")])


def test_published_schema_and_request_example():
    published = json.loads((EXAMPLES.parent / "docs/schemas/Group2Operations.json").read_text())
    assert published == contract_schema()
    assert set(published["properties"]) == set(OPERATIONS)
    req = RuleRequest.model_validate_json((EXAMPLES / "group2/rule-request.json").read_bytes())
    bundle = JsonEngineeringProvider((EXAMPLES / "group2/rule-response.json").read_text())
    assert EngineeringClient(bundle).call("initialize_rules", req) == EngineeringClient(DecemberPilot()).call("initialize_rules", req)
