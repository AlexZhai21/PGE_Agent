"""Exercise the original conductor contract with invented ratings and costs."""
from datetime import date

import pytest

from pge_agent.contracts.engineering_inputs import ConductorCandidate, ConductorInputs, StaffResource
from pge_agent.contracts.group2 import (EngineeringMaterial, EngineeringProject, EngineeringRequest, RuleRequest,
                                       ScheduleRequest, ValidationRequest)
from pge_agent.contracts.planning import PlanningProposal, ProposedTask
from pge_agent.providers.group2 import EngineeringClient, conductors, installed_engineering
from pge_agent.providers.group2.pilot import DecemberPilot
from pge_agent.providers.group2.reviewed_inputs import ReviewedInputs


AS_OF = date(2030, 1, 7)
START = date(2031, 2, 14)
BASE = "Demo B ACSS"
ALTERNATE = "Demo C ACCC"


@pytest.fixture
def reviewed_screen(monkeypatch):
    policy = conductors.ScreeningPolicy(prescreen="technical_veto", weights={"clearance": 3, "future_capacity": 1})
    monkeypatch.setattr(conductors, "SCREENING", policy)
    return {"technical_veto": "no", "clearance": "yes", "future_capacity": "na"}


def sample_project(answers=None, selection=None):
    candidates = [
        ConductorCandidate(candidate_id=name, seasonal_ampacity={"summer": rating, "winter": rating + 200},
                           cost_per_foot=price, structure_modifications={"support": 1},
                           modification_unit_costs={"support": 1000}, other_cost=1000)
        for name, rating, price in (("Demo A AAC", 1000, 1), (BASE, 1400, 2), (ALTERNATE, 1600, 2.05))
    ]
    return EngineeringProject(
        project_type="Reconductor", project_name="Synthetic conductor comparison", line_miles=1,
        affected_locations=4, confirmed_start=START, construction_start=START,
        target_ifc=date(2030, 10, 1), project_start=date(2030, 2, 1), complexity="high",
        conductor=ConductorInputs(season="summer", required_ampacity=1100, candidates=candidates,
                                  screening_answers=answers or {}, selected_candidate_id=selection),
        materials=[EngineeringMaterial(material_id=identifier, name=name, specification=spec,
                    lead_weeks=lead, actual_order=AS_OF, confirmed_delivery=date(2030, 4, day))
                   for identifier, name, spec, lead, day in (
                       ("base", "Conventional option", BASE, 10, 1),
                       ("alternate", "Advanced option", ALTERNATE, 12, 15),
                   )],
        permitting="None", outage_required=False, contracted_engineering=False,
        staff_resources=[StaffResource(role="Design", count=1, fraction_fte=1),
                         StaffResource(role="Checking", count=1, fraction_fte=1, independent_qc=True)],
    )


def request_for(client, project):
    request = RuleRequest(project=project, as_of=AS_OF)
    rules = client.call("initialize_rules", request)
    return EngineeringRequest(**request.model_dump(), rules=rules)


def test_financial_comparison_uses_supplied_ratings_and_costs(monkeypatch):
    monkeypatch.setattr(conductors, "SCREENING", None)
    client = installed_engineering()
    result = client.call("assess_conductor", request_for(client, sample_project()))
    assert result.status == "partial" and result.data.screen == "pending"
    assert [row.eligible for row in result.data.candidates] == [False, True, True]
    assert [row.total_cost for row in result.data.candidates] == pytest.approx([17840, 33680, 34472])
    assert result.data.recommended_candidate == ALTERNATE


def test_screen_uses_configured_weights_and_technical_veto(reviewed_screen):
    assert conductors.screen_answers(reviewed_screen) == ("go", 3, [])
    veto = reviewed_screen | {"technical_veto": "yes"}
    assert conductors.screen_answers(veto) == ("no_go", 3, [])
    neutral = reviewed_screen | {"clearance": "na"}
    assert conductors.screen_answers(neutral) == ("no_go", 0, [])


def test_approved_option_uses_its_own_record_and_adds_review_hours(reviewed_screen):
    before = sample_project(reviewed_screen)
    after = sample_project(reviewed_screen, ALTERNATE)
    review = {"current_material_id": "base", "options": {
        ALTERNATE: {"material_id": "alternate", "affected_locations": 4, "hours_per_location": 3},
    }}
    phases = {"scope": 8, "design_30": 8, "design_60": 8, "final_review": 16, "ifc": 8}
    records = [ReviewedInputs.for_project(project, as_of=AS_OF, source_ref="Synthetic engineering test",
               conductor=review, phase_hours=phases, demo=True) for project in (before, after)]
    client = EngineeringClient(DecemberPilot(records), allow_demo=True)

    def make_plan(project, phase_ids):
        request = request_for(client, project)
        tasks = [ProposedTask(task_id=task, phase=task, prerequisites=phase_ids[i - 1:i])
                 for i, task in enumerate(phase_ids)]
        return ScheduleRequest(**request.model_dump(), hours=client.call("calculate_hours", request),
            materials=client.call("check_material_feasibility", request),
            guardrails=client.call("calculate_guardrails", request), conductor=client.call("assess_conductor", request),
            proposal=PlanningProposal(tasks=tasks, rationale="Synthetic test plan", staffing=project.staff_resources))

    phase_ids = list(phases)
    initial = make_plan(before, phase_ids)
    initial_schedule = client.call("calculate_schedule", initial)
    assert initial.materials.data.materials[0].material_id == "base"
    assert initial.hours.data.expected == 48
    incomplete = client.call("calculate_schedule", make_plan(after, phase_ids))
    assert incomplete.status == "partial" and conductors.REVIEW_TASK in incomplete.findings[0].message
    revised = make_plan(after, [*phase_ids[:3], conductors.REVIEW_TASK, *phase_ids[3:]])
    revised_schedule = client.call("calculate_schedule", revised)
    assert revised.materials.data.materials[0].material_id == "alternate"
    assert revised.hours.data.expected == 60 and revised.hours.data.adders == {"advanced_conductor": 12}
    assert revised_schedule.data.milestones["External Target IFC"] > initial_schedule.data.milestones["External Target IFC"]
    validation = client.call("validate_forecast", ValidationRequest(**revised.model_dump(), schedule=revised_schedule))
    assert validation.data.feasibility == "feasible"
