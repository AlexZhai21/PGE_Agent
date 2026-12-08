import json
from datetime import date
from pathlib import Path

import pytest

from pge_agent.adapters import JsonForecaster
from pge_agent.contracts.engineering_inputs import StaffResource
from pge_agent.contracts.group2 import (OPERATIONS, ConductorAssessment, EngineeringMaterial, EngineeringProject,
                                       EngineeringRequest, PlanningProposal,
                                       RuleRequest, ScheduleRequest, ValidationRequest, Verdict, contract_schema)
from pge_agent.contracts.planning import ProposedTask
from pge_agent.models import ProjectRecord, fingerprint
from pge_agent.providers.demo.group2 import DemoEngineeringProvider
from pge_agent.providers.group2 import ComponentError, EngineeringClient, JsonEngineeringProvider, installed_engineering
from pge_agent.providers.group2.client import result_for
from pge_agent.providers.group2.pilot import DecemberPilot
from pge_agent.providers.group2.reviewed_inputs import ReviewedInputs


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


def client_with_review(project, **inputs):
    record = ReviewedInputs.for_project(project, as_of=AS_OF, source_ref="Group 2 contract test", **inputs)
    return EngineeringClient(DecemberPilot([record]), allow_demo=record.demo)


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


def test_reviewed_material_hours_use_fixed_and_ranged_allowances():
    project = reviewed(materials=[
        EngineeringMaterial(name="Fiberglass poles", quantity=12),
        EngineeringMaterial(name="TSP assemblies", quantity=30),
        EngineeringMaterial(name="Other steel components", specification="LDSP", quantity=60),
    ])
    client = client_with_review(project, material_hours={"frp_locations": 10, "specialty_steel_locations": 5,
                                                         "specialty_steel_hours_per_location": 2.5})
    response = client.call("calculate_hours", engineering(client, project))
    assert response.status == "available"
    assert response.data.baseline == 504
    assert response.data.adders == {"frp": 20, "specialty_steel": 12.5}
    assert (response.data.low, response.data.expected, response.data.high) == (529, 536.5, 539)
    calculations = {row.calculation_id: row for row in response.calculations}
    assert calculations[response.numeric_refs["adders.specialty_steel"]].unit == "hours"
    assert any(row.source_ref == "Public prototype defaults" for row in response.evidence)


def test_reviewed_record_is_bound_to_project_date_and_rule_envelope():
    project = reviewed(interface="distribution", interface_confirmed=True,
                       materials=[EngineeringMaterial(name="FRP poles", quantity=42)])
    client = client_with_review(project, material_hours={"frp_locations": 42})
    request = engineering(client, project)
    original = client.call("calculate_hours", request)
    assert original.data.expected == 756

    replacement = client_with_review(project, material_hours={"frp_locations": 0})
    with pytest.raises(ComponentError) as invalid:
        replacement.call("calculate_hours", request)
    assert invalid.value.kind == "provider_error"
    refreshed = replacement.call("calculate_hours", engineering(replacement, project))
    assert refreshed.data.expected == 672 and refreshed.request_fingerprint != original.request_fingerprint

    new_scope = project.model_copy(update={"affected_locations": 41})
    unbound = client.call("calculate_hours", engineering(client, new_scope))
    assert unbound.status == "partial" and unbound.data.expected == 41 * 16
    new_date = date(2026, 12, 7)
    rules = client.call("initialize_rules", RuleRequest(project=project, as_of=new_date))
    unbound = client.call("calculate_hours", EngineeringRequest(project=project, as_of=new_date, rules=rules))
    assert unbound.status == "partial" and unbound.data.expected == 672


@pytest.mark.parametrize("steel_rate", [None, 4])
def test_material_scope_and_ranged_rate_need_review(steel_rate):
    project = reviewed(materials=[EngineeringMaterial(name="FRP poles", quantity=43),
                                  EngineeringMaterial(name="LDSP poles", quantity=6)])
    steel = {"specialty_steel_locations": 5, "specialty_steel_hours_per_location": steel_rate}
    client = client_with_review(project, material_hours=steel)
    response = client.call("calculate_hours", engineering(client, project))
    assert response.status == "partial"
    assert response.data.expected == 504 and response.data.adders == {}
    assert response.data.low is None and response.data.high is None
    assert {item.id for item in response.findings} == {"material-hours:frp", "material-hours:specialty_steel"}
    assert any("5–15 added hours" in text for text in response.limitations)

    client = client_with_review(project, material_hours=steel | {"frp_locations": 43})
    response = client.call("calculate_hours", engineering(client, project))
    assert response.data.expected == 504
    assert response.findings[0].id == "material-hours:frp"

    client = client_with_review(project, material_hours={"frp_locations": 0, "specialty_steel_locations": 0})
    response = client.call("calculate_hours", engineering(client, project))
    assert response.status == "available" and response.data.expected == 504
    assert response.data.adders == {"frp": 0, "specialty_steel": 0}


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
    assert "99 calendar days" in result.findings[0].message
    assert "2028-02-25" in result.findings[0].message
    guardrails = client.call("calculate_guardrails", request).data
    assert (guardrails.deadlines[0].latest - guardrails.deadlines[0].internal_target).days == 42
    material.lead_weeks = None
    request = engineering(client, reviewed(complexity="very_high", materials=[material]))
    assert client.call("calculate_guardrails", request).data.deadlines == []
    assert client.call("check_material_feasibility", request).data.materials[0].latest_order is None


def test_actual_order_drives_estimate_but_reservation_needs_a_site_date():
    client = EngineeringClient(DecemberPilot())
    item = EngineeringMaterial(material_id="frp", name="FRP poles", lead_weeks=20,
                               planned_order=date(2027, 6, 1), actual_order=date(2026, 12, 1), reserved=True)
    result = client.call("check_material_feasibility", engineering(client, reviewed(materials=[item])))
    row = result.data.materials[0]
    assert row.estimated_delivery == date(2027, 4, 20)
    assert row.latest_order == date(2026, 12, 3) and row.preferred_order is None
    assert result.status == "partial" and result.data.feasibility == "unknown"
    assert row.earliest_construction is None
    assert result.findings[0].affected_fields == ["materials.frp.confirmed_delivery"]


def test_earlier_site_requirement_cannot_be_cleared_by_moving_construction():
    client = EngineeringClient(DecemberPilot())
    item = EngineeringMaterial(material_id="frp", name="FRP poles", need_by=date(2027, 4, 20),
                               confirmed_delivery=date(2027, 4, 21))
    project = reviewed(materials=[item, EngineeringMaterial(material_id="wire", name="Wire")])
    result = client.call("check_material_feasibility", engineering(client, project))
    assert result.status == "partial" and result.data.feasibility == "infeasible"
    assert result.data.materials[0].need_by == item.need_by
    assert result.data.materials[0].earliest_construction is None
    by_item = {finding.affected_material_ids[0]: finding for finding in result.findings}
    assert by_item["frp"].severity == "blocker"
    assert by_item["frp"].affected_fields == ["materials.frp.confirmed_delivery"]
    assert "materials.wire.reserved" in by_item["wire"].affected_fields


def test_material_deadline_requires_the_current_start_to_be_confirmed():
    client = EngineeringClient(DecemberPilot())
    project = reviewed(construction_start=date(2027, 11, 23), materials=[
        EngineeringMaterial(material_id="frp", name="FRP poles", confirmed_delivery=date(2027, 4, 27))])
    result = client.call("check_material_feasibility", engineering(client, project))
    assert result.data.feasibility == "unknown"
    assert result.data.materials[0].need_by is None
    assert result.findings[0].affected_fields == ["construction_start"]
    assert result.findings[0].kind == "missing_required" and result.findings[0].severity == "blocker"


@pytest.mark.parametrize("count", [0, None])
def test_missing_or_inapplicable_count_is_not_zero_hours(count):
    client = EngineeringClient(DecemberPilot())
    result = client.call("calculate_hours", engineering(client, reviewed(affected_locations=count)))
    assert result.data is None and result.findings[0].kind == "missing_required"


def test_rules_reject_substation_and_missing_conductor_inputs_are_pending():
    client = EngineeringClient(DecemberPilot())
    assert client.call("initialize_rules", RuleRequest(project=reviewed(project_type="Substation"), as_of=AS_OF)).status == "unavailable"
    request = engineering(client, reviewed())
    result = client.call("assess_conductor", request)
    assert result.status == "partial" and result.data.screen == "pending" and result.limitations


def explicit_schedule_case(*, permit_requirements=(), sampled_hours=True, **changes):
    project = reviewed(**(dict(affected_locations=2, target_ifc=date(2027, 9, 30), permitting="None",
        outage_required=False, contracted_engineering=False,
        staff_resources=[StaffResource(role="Design", count=1, fraction_fte=1, parallel_work_allowed=True),
                         StaffResource(role="Checker", count=1, fraction_fte=0.5, independent_qc=True)],
        materials=[EngineeringMaterial(name="Poles", confirmed_delivery=date(2027, 4, 20))]) | changes))
    if sampled_hours:
        client = client_with_review(project, permit_requirements=permit_requirements, demo=True, phase_hours={
            "scope": 8, "field_notes": 8, "design_30": 0, "design_60": 4, "final_review": 4, "ifc": 0,
        })
    else:
        client = installed_engineering()
    request = engineering(client, project)
    plan = planning(client, request)
    tasks = [ProposedTask(task_id=task, phase=task, prerequisites=parents) for task, parents in (
        ("scope", []), ("field_notes", []), ("design_30", ["scope", "field_notes"]), ("design_60", ["design_30"]),
        ("final_review", ["design_60"]), ("ifc", ["final_review"]),
    )]
    return client, plan.model_copy(update={"proposal": PlanningProposal(tasks=tasks, rationale="Explicit schedule fixture",
                                                                         staffing=project.staff_resources)})


def test_schedule_uses_shared_capacity_dependencies_and_independent_checking():
    client, plan = explicit_schedule_case()
    schedule = client.call("calculate_schedule", plan)
    assert schedule.demo and schedule.status == "available"
    assert schedule.data.order_prerequisite == "feasible"
    tasks = {task.task_id: task for task in schedule.data.tasks}
    assert tasks["scope"].finish == date(2026, 12, 7)
    assert tasks["field_notes"].finish == date(2026, 12, 8)
    assert tasks["design_30"].finish == tasks["field_notes"].finish
    assert tasks["final_review"].start == date(2026, 12, 10)
    assert tasks["final_review"].workdays == 1
    assert schedule.data.capacity_hours_per_week == {"Design": 40, "Checker": 20}
    assert schedule.data.milestones["External Target IFC"] == date(2026, 12, 10)
    validated = client.call("validate_forecast", ValidationRequest(**plan.model_dump(), schedule=schedule))
    assert validated.data.feasibility == "feasible" and validated.demo


def test_expired_capacity_window_and_ifc_miss_have_hard_findings():
    short_staffing = [StaffResource(role="Design", count=1, fraction_fte=1, available_until=date(2026, 12, 7))]
    client, plan = explicit_schedule_case(staff_resources=short_staffing)
    schedule = client.call("calculate_schedule", plan)
    assert schedule.status == "partial"
    hard, = schedule.findings
    assert hard.kind == "infeasible" and hard.severity == "blocker" and "8 hours" in hard.message
    validated = client.call("validate_forecast", ValidationRequest(**plan.model_dump(), schedule=schedule))
    assert validated.data.feasibility == "infeasible"

    client, plan = explicit_schedule_case(target_ifc=date(2026, 12, 8))
    schedule = client.call("calculate_schedule", plan)
    validated = client.call("validate_forecast", ValidationRequest(**plan.model_dump(), schedule=schedule))
    finding, = validated.findings
    assert validated.data.feasibility == "infeasible" and finding.severity == "blocker"
    assert (finding.expected, finding.observed) == ("2026-12-08", "2026-12-10")


def test_ifc_permit_moves_release_to_workday_and_holds_off_feasibility():
    permit = {"name": "IFC permit", "needed_for": "ifc", "forecast_approval": "2026-12-12"}
    client, pending = explicit_schedule_case(permit_requirements=[permit])
    schedule = client.call("calculate_schedule", pending)
    assert schedule.data.milestones["External Target IFC"] == date(2026, 12, 14)
    assert "Permit approval moves IFC release from 2026-12-10 to 2026-12-14." in schedule.data.critical_drivers
    validation = client.call("validate_forecast", ValidationRequest(**pending.model_dump(), schedule=schedule))
    assert validation.data.feasibility == "unknown"
    assert validation.findings[0].id == "permit-pending:IFC permit"

    client, revised = explicit_schedule_case(permit_requirements=[permit | {"confirmed_approval": "2026-12-09"}])
    schedule = client.call("calculate_schedule", revised)
    assert schedule.data.milestones["External Target IFC"] == date(2026, 12, 10)
    validation = client.call("validate_forecast", ValidationRequest(**revised.model_dump(), schedule=schedule))
    assert validation.data.feasibility == "feasible" and validation.findings == []


def test_independent_permit_deadline_requires_permit_review():
    client, plan = explicit_schedule_case(permit_requirements=[{
        "name": "Agency approval", "needed_for": "construction_start",
        "required_by": "2027-10-29", "confirmed_approval": "2027-11-02",
    }])
    schedule = client.call("calculate_schedule", plan)
    validated = client.call("validate_forecast", ValidationRequest(**plan.model_dump(), schedule=schedule))
    finding, = validated.findings
    assert validated.data.feasibility == "infeasible"
    assert finding.affected_fields == []
    assert "independent approval deadline" in finding.message


def test_schedule_without_allocated_hours_stays_partial():
    client, plan = explicit_schedule_case(sampled_hours=False)
    schedule = client.call("calculate_schedule", plan)
    assert schedule.status == "partial" and schedule.data.tasks == []
    assert schedule.findings[0].id == "phase-effort"
    result = client.call("validate_forecast", ValidationRequest(**plan.model_dump(), schedule=schedule))
    assert result.status == "partial" and result.data.feasibility == "unknown"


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
    assert set(installed_engineering().supported_operations) == set(OPERATIONS)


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
