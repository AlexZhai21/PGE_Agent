from datetime import date

import pymupdf
import pytest

from pge_agent.application.review import material_verdict
from pge_agent.engineering.calculations import calculate, material_timing
from pge_agent.engineering.inputs import ForecastProject, Material
from pge_agent.engineering.references import load_reference
from pge_agent.planning.forecast import (
    DesignTiming,
    Proposal,
    Task,
    TimingChoices,
    choose_design_timing,
    schedule,
)
from pge_agent.reporting.forecast import build_pdf
from pge_agent.reporting.template import hours_rows, material_rows, milestone_rows


@pytest.fixture
def context(rulebook):
    project = ForecastProject(
        project_name="Fictional Delta crossing",
        scope="Provide field support during construction and issue final as-built drawings.",
        confirmed_start=date(2032, 5, 12),
        affected_locations=20,
        engineers=1,
        reviewers=1,
        construction_finish=date(2032, 12, 15),
        holidays=[],
        material_scope_confirmed=True,
        outage_phases="two outages",
        interface_complexity="Rail interface",
        materials=[Material(name="SEECO RG post-insulators")],
    )
    ctx = calculate(
        project,
        date(2026, 12, 8),
        load_reference(rulebook),
        lambda _: {
            "status": "unavailable",
            "comparables": [],
            "limitations": ["No compatible observations."],
        },
        [],
        1,
    )
    ctx["material_verdict"] = material_verdict(ctx)
    return ctx


def tasks():
    rows = [
        ("scope", "Scoping / Modeling", 60),
        ("field", "30%", 52),
        ("package", "30%", 28),
        ("refine", "60%", 38),
        ("qc", "IFC", 20),
        ("support", "Construction Support", 32),
        ("records", "Closeout / As-Built", 10),
    ]
    items = []
    for key, phase, hours in rows:
        items.append(
            Task(
                id=key,
                name=key,
                phase=phase,
                role="independent QC" if key == "qc" else "engineering",
                after=[items[-1].id] if items else [],
                hours=hours,
                rationale="Synthetic allocation.",
                scope_quote={
                    "support": "field support during construction",
                    "records": "issue final as-built drawings",
                }.get(key),
            )
        )
    return Proposal(
        tasks=items, walkdown_id="field", rationale="Use reviewed work and gates."
    )


def test_template_categories_dates_and_post_release_scope(context):
    proposal = tasks()
    sched = schedule(context, proposal)
    plan = dict(
        proposal=proposal.model_dump(),
        schedule=sched,
        mode="Engineer-reviewed scenario",
    )
    hours = hours_rows(context, plan)
    assert [r[0] for r in hours] == [
        "Scoping / Modeling",
        "30% Design",
        "60% Design",
        "90% / IFC",
        "Construction Support",
        "Closeout / As-Built",
        "Expected Total",
        "Low / High Range",
        "Confidence",
    ]
    assert [r[1] for r in hours[:7]] == ["60", "80", "38", "20", "32", "10", "240"]
    dates = {t["id"]: t for t in sched["tasks"]}
    assert dates["field"]["finish"] <= context["materials"][0]["formal_order_by"]
    assert (
        dates["package"]["finish"]
        <= dates["refine"]["finish"]
        < sched["forecast_ifc"]
        < context["project"]["confirmed_start"]
    )
    assert (
        sched["phases"]["60%"]["finish"]
        == context["guardrails"]["milestones"][1]["target"]
    )
    assert sched["forecast_ifc"].startswith("2032")
    assert dates["support"]["start"] >= context["project"]["confirmed_start"]
    assert dates["records"]["start"] >= context["project"]["construction_finish"]
    assert milestone_rows(context, plan)[-1][1:3] == (None, "Not supplied")
    plan["proposal"]["alternatives"] = [
        "Unsupported claim about a confirmed staffing commitment."
    ]
    with pymupdf.open(
        stream=build_pdf(context, plan, "delta-aa.pdf"), filetype="pdf"
    ) as doc:
        assert all(p.rect.width > p.rect.height for p in doc)
        report = " ".join(" ".join(p.get_text().split()) for p in doc)
    assert "Unsupported claim" not in report
    labels = [
        "1. Executive Summary",
        "Project Snapshot",
        "Project Name",
        "Project Number",
        "Project Type",
        "Voltage",
        "Structures",
        "Line Miles",
        "Terrain",
        "HFTD Tier",
        "Permitting",
        "Outage Required / Phases",
        "Interface Complexity",
        "Long-Lead Materials",
        "Target IFC Date",
        "Schedule Control Dashboard",
        "Target IFC Date",
        "Buffered IFC Date",
        "Schedule Buffer",
        "Project Classification",
        "Critical Path Driver",
        "Schedule Status",
        "Current Recovery Need",
        "Required Milestone Dates",
        "Required Date",
        "Status",
        "Notes",
        *[r[0] for r in milestone_rows(context, plan)],
        "Long-Lead Material Schedule",
        "Material",
        "Need-By",
        "Lead Wks",
        "Order-By",
        "Buffered Order-By",
        "Engineering Action",
        "Status",
        "Notes",
        "Engineering Hours Forecast",
        *[r[0] for r in hours],
        "Critical Path and Risks",
        "Rank",
        "Driver",
        "Date",
        "Impact",
        "Required Action",
        "Assumptions and Source Basis",
        "Final Report Caveat",
    ]
    pos = 0
    for label in labels:
        pos = report.index(label, pos) + len(label)
    assert "two outages" in report and "Rail interface" in report and "{{" not in report
    context["project"]["construction_finish"] = None
    proposal.tasks[-2].hours, proposal.tasks[-1].hours = 4, 38
    undated = schedule(context, proposal)
    assert undated["forecast_ifc"] == sched["forecast_ifc"]
    assert undated["tasks"][-1]["finish"] is None
    proposal.tasks[-1].scope_quote = "invented scope"
    with pytest.raises(ValueError, match="supporting quote"):
        schedule(context, proposal)


def test_external_commitment_and_missing_capacities(context):
    proposal = tasks()
    context["project"]["target_ifc"] = "2030-08-20"
    sched = schedule(context, proposal)
    assert sched["phases"]["60%"]["finish"] < sched["forecast_ifc"] <= "2030-08-20"
    context["project"]["available_from"] = "2031-11-25"
    late = schedule(context, proposal)
    assert late["ifc_variance_days"] > 0 and late["review_action"]
    context["project"]["reviewers"] = 0
    assert schedule(context, proposal)["forecast_ifc"] is None
    context["project"]["reviewers"] = 1
    proposal.tasks[0].activity = "conductor assessment"
    with pytest.raises(ValueError, match="no established scope"):
        schedule(context, proposal)


def test_current_matching_and_historical_scenario_cells(context):
    rules = context["rules"]

    def timing(m):
        return material_timing(m, date(2032, 5, 12), date(2026, 12, 8), rules)

    assert timing(Material(name=" seeco RG POST-insulators "))["lead_weeks"] == 72
    assert (
        timing(Material(name="Switches without RG", supplier="SEECO"))["lead_weeks"]
        == 12
    )
    assert (
        timing(Material(name="switch with RG post insulators", supplier="SEECO"))[
            "lead_weeks"
        ]
        is None
    )
    assert (
        timing(Material(name="Wire, 30-strand", specification="ACSR 19 strands"))[
            "lead_weeks"
        ]
        is None
    )
    assert (
        timing(Material(name="Wire", specification="ACSR 22 strands"))["lead_weeks"]
        is None
    )
    assert (
        timing(
            Material(
                name="FRP",
                lead_weeks=27,
                lead_source="Project quote",
                lead_as_of=date(2026, 12, 1),
            )
        )["lead_weeks"]
        == 27
    )
    pole = timing(Material(name="FRP poles"))
    context["materials"] = [pole]
    proposal = tasks()
    plan = dict(proposal=proposal.model_dump(), schedule=schedule(context, proposal))
    row = material_rows(context, plan)[0]
    assert (
        row[2] == "20 (scenario)"
        and row[3] == pole["historical_scenario"]["formal_order_by"] + " (scenario)"
    )
    assert row[4] == pole["historical_scenario"]["initiate_by"] + " (scenario)"
    assert row[6] == "Historical only" and pole["formal_order_by"] is None


def test_formal_order_waits_for_specification_and_walkdown(context):
    proposal = tasks()
    spec = proposal.tasks[2]
    spec.activity = "material requirements"
    spec.order_materials = [context["materials"][0]["name"]]
    sched = schedule(context, proposal)
    order = sched["procurement"][0]
    assert order["gate_tasks"] == ["field", "package"]
    finish = {t["id"]: t["finish"] for t in sched["tasks"]}
    assert (
        finish["field"]
        <= finish["package"]
        == order["engineering_ready"]
        <= order["planned_order"]
        <= order["formal_deadline"]
    )
    assert (
        sched["forecast_ifc"]
        > sched["phases"]["60%"]["finish"]
        > order["planned_order"]
    )
    spec.order_materials = ["Different material"]
    with pytest.raises(ValueError, match="known project material"):
        schedule(context, proposal)


@pytest.mark.parametrize("contracted", [False, True])
def test_agent_can_advance_design_and_engineer_can_change_it(context, contracted):
    context["project"]["contracted_engineering"] = contracted
    proposal = tasks()
    base = schedule(context, proposal)
    proposal.design_timing = [
        DesignTiming(
            phase="30%",
            preference="continue",
            rationale="Finish the drawings with the walkdown team.",
        )
    ]
    early = schedule(context, proposal)
    phase = early["phases"]["30%"]
    assert (
        phase["finish"]
        == base["phases"]["30%"]["continuous_finish"]
        < phase["internal_target"]
        < phase["latest"]
    )
    assert (
        phase["timing"]["source"] == "Agent"
        and phase["finish"] < base["phases"]["30%"]["finish"]
    )
    assert [(t["id"], t["hours"]) for t in early["tasks"]] == [
        (t["id"], t["hours"]) for t in base["tasks"]
    ]
    assert early["procurement"] == base["procurement"]
    assert early["phases"]["60%"]["finish"] == base["phases"]["60%"]["finish"]
    assert early["procurement"][0]["planned_order"] >= next(
        t["finish"] for t in early["tasks"] if t["id"] == "field"
    )
    assert (
        not contracted or early["material_assessment"]["status"] == "conditional_miss"
    )

    context["project"]["design_preferences"] = {"30%": phase["internal_target"]}
    reviewed = schedule(context, proposal)
    reviewed_phase = reviewed["phases"]["30%"]
    assert reviewed_phase["timing"]["source"] == "Engineer"
    assert reviewed_phase["finish"] == base["phases"]["30%"]["finish"]
    assert reviewed_phase["continuous_finish"] == phase["finish"]
    assert reviewed_phase["latest"] == phase["latest"]

    context["project"]["design_preferences"] = {}
    proposal.design_timing = [
        DesignTiming(
            phase="60%", preference="2040-01-01", rationale="Delay the design."
        )
    ]
    with pytest.raises(ValueError, match="exceeds its required deadline"):
        schedule(context, proposal)


def test_calculated_risks_follow_the_plan_and_cited_evidence(context):
    context["project"]["engineer_risks"] = ["Unsubstantiated risk."]
    context["history"]["limitations"] = ["Unsubstantiated historical concern."]
    proposal = tasks()
    initial = schedule(context, proposal)
    row = next(
        r for r in initial["risk_register"] if r["rule"] == "Material site readiness"
    )
    assert row["inputs"]["margin_days"] == 0 and row["inputs"]["lead_weeks"] == 72
    assert initial["critical_path_ids"][-1] == "qc"
    assert {r["source"] for r in initial["risk_register"]} == {"Calculation"}
    assert "Unsubstantiated" not in str(initial["risk_register"])
    context["project"]["contracted_engineering"] = True
    delayed = schedule(context, proposal)
    miss = next(
        r for r in delayed["risk_register"] if r["rule"] == "Material site readiness"
    )
    assert delayed["material_assessment"]["status"] == "conditional_miss"
    assert (
        miss["inputs"]["margin_days"] < 0
        and miss["inputs"]["status"] == "conditional_miss"
    )
    assert any(
        r["rule"] == "Design deadline and reserve" for r in delayed["risk_register"]
    )
    context["project"]["contracted_engineering"] = False
    assert schedule(context, proposal)["risk_register"] == initial["risk_register"]


@pytest.mark.parametrize("documented", [True, False])
def test_planner_sees_dated_options_and_must_support_deliberate_waits(
    context, documented
):
    basis = (
        "Stage detailed drawings for the railway review window."
        if documented
        else "Unrecorded assumption"
    )

    class Model:
        calls = 0

        def structured(self, messages, schema, limit):
            self.calls += 1
            if self.calls == 1:
                import json

                scenarios = json.loads(messages[1]["content"])
                assert (
                    scenarios["continuous_schedule"]["designs"]["30%"]["finish"]
                    < scenarios["target_schedule"]["designs"]["30%"]["finish"]
                )
                assert (
                    scenarios["target_schedule"]["material_readiness"][0]["margin_days"]
                    == 0
                )
            return TimingChoices(
                phases=[
                    DesignTiming(
                        phase="30%",
                        preference="target" if self.calls == 1 else "continue",
                        rationale="Respect the reviewed scope.",
                        wait_evidence=basis if self.calls == 1 else None,
                    ),
                    DesignTiming(
                        phase="60%",
                        preference="continue",
                        rationale="Continue the same work.",
                    ),
                ]
            )

    # A phrase copied from ordinary scope cannot create a scheduling restriction.
    context["project"]["scope"] += " " + basis
    if documented:
        context["project"]["aa_passages"] = [
            dict(section="Design timing constraint", text=basis, evidence_id="staging")
        ]
        context["evidence"].append(
            dict(
                field="aa_timing_constraints",
                origin="document",
                page=2,
                original_text=basis,
                evidence_id="staging",
            )
        )
    proposal = tasks()
    selected, checked, _, feedback = choose_design_timing(
        context, proposal, schedule(context, proposal), Model(), context["project"]
    )
    assert selected.design_timing[0].preference == (
        "target" if documented else "continue"
    )
    assert len(feedback) == (0 if documented else 1)
    assert checked["phases"]["30%"]["timing"]["source"] == "Agent"
