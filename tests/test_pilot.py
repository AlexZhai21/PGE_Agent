from datetime import date
from pathlib import Path

from pge_agent.intake import DocumentParser, FactExtractor, apply_fact, autofill_candidates
from pge_agent.models import DocumentPage, ParsedDocument, ProjectRecord
from pge_agent.reporting import render_report
from pge_agent.workflow import generate


def intake(doc):
    project = ProjectRecord()
    evidence = FactExtractor().extract(doc)
    for fact in autofill_candidates(project, evidence):
        project, evidence = apply_fact(project, evidence, fact.evidence_id)
    return project, evidence


def test_uploaded_line_forecast_and_engineer_revision():
    path = Path(__file__).parents[1] / "examples/north-valley-synthetic-aa.pdf"
    doc = DocumentParser().parse(path.read_bytes(), path.name)
    project, evidence = intake(doc)
    first = generate(project, evidence, [doc])
    assert first.demo and len(first.history.comparables) == 3
    assert not first.validation_errors
    assert first.forecast.hours.total == 504  # 42 affected, not all 110 structures
    assert not first.forecast.milestones
    project.confirmed_start = project.construction_start
    project.interface = "distribution"
    project.complexity = "standard"
    project.materials[0].planned_order = date(2027, 1, 1)
    project.materials[0].lead_weeks = 10
    reviewed = generate(project, evidence, [doc], parent_run_id=first.run_id)
    assert reviewed.forecast.hours.total == 672
    assert reviewed.forecast.materials[0].need_by == date(2027, 4, 22)
    assert not reviewed.forecast.risks and not reviewed.validation_errors
    project.materials[0].lead_weeks = 30
    late = generate(project, evidence, [doc], parent_run_id=reviewed.run_id)
    assert late.forecast.milestones == reviewed.forecast.milestones
    assert late.forecast.materials[0].status == "Late delivery"
    project.proposed_milestones["30% Design Complete"] = project.construction_start
    revision = generate(project, evidence, [doc], parent_run_id=late.run_id)
    assert revision.forecast.milestones[0].status == "Rule violation"
    assert "Move the design milestone earlier" in render_report(revision)
    assert not revision.validation_errors


def test_multiline_aa_risks_and_unresolved_milestone_reach_report():
    text = """Project Type: Substation replacement
E) Estimated project implementation and completion timeline
Construction Start
G) Issues and Risks
Risk Description Likelihood (H,M,L) Mitigation Strategy
1. Resources (Engineering and
Construction) M Finalize the crew schedule.
2. Clearances M Contact operations.
3. Material delivery L Order long lead material early.
H) Long Lead Time Materials Risk
Review equipment timing.
"""
    doc = ParsedDocument(name="test.pdf", sha256="unit", document_id="unit",
        pages=[DocumentPage(page=5, text=text)])
    project, evidence = intake(doc)
    run = generate(project, evidence, [doc])
    assert [r.likelihood for r in run.forecast.risks] == ["Medium", "Medium", "Low"]
    assert len({r.evidence_id for r in project.aa_risks}) == 3
    assert project.construction_start is None and run.forecast.hours.total is None
    assert "Order long lead material early." in render_report(run)
    assert not run.validation_errors and not run.demo


def test_engineer_proposals_within_deadlines_still_require_correct_order():
    project = ProjectRecord(project_type="Transmission line", affected_locations=2,
        construction_start=date(2027, 11, 18), confirmed_start=date(2027, 11, 18),
        complexity="standard", proposed_milestones={"60% Design Complete": date(2027, 7, 1)})
    run = generate(project)
    design30, design60 = run.forecast.milestones
    assert (design30.external_forecast - design30.internal_target).days == 42
    assert design60.status == "Sequence conflict"
    assert run.forecast.risks[0].impact == design60.name
    assert not run.demo and run.history.status == "unavailable" and not run.validation_errors
