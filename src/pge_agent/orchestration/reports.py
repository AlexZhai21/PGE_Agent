"""Persist draft artifacts from checked provider results and reviewed inputs."""

import json
from uuid import uuid5

from playwright.sync_api import Error as BrowserError

from ..adapters import TemplateWriter
from ..models import AssessmentRun, ForecastResult, Hours, MaterialResult, Milestone, Phase, Resource, Risk
from ..pdf_review import render_pdf
from ..reporting import render_report
from ..storage import save_content
from .state import DraftReport


def engineering_results(checkpoint):
    for name in ("rules", "material", "conductor", "hours", "guardrails", "schedule", "validation"):
        result = getattr(checkpoint.results, name)
        if result is not None:
            yield result


def validation_state(checkpoint):
    results = checkpoint.results
    validation = results.validation
    if checkpoint.planning_stalled or validation is None or validation.status != "available" or not validation.data:
        return "unknown"
    if any(f.severity == "blocker" for item in engineering_results(checkpoint) for f in item.findings):
        return "infeasible" if validation.data.feasibility == "infeasible" else "unknown"
    if (
        results.rules.status != "available" or results.schedule.data.order_prerequisite != "feasible"
    ):
        return "unknown"
    conductor = results.conductor
    if validation.data.feasibility != "feasible":
        return validation.data.feasibility
    if (
        conductor is None or conductor.status != "available" or conductor.data is None
        or conductor.data.screen in {"pending", "no_go"} or conductor.data.applicable is None
    ):
        return "unknown"
    return "feasible"


def compile_risks(checkpoint):
    risks = [
        Risk(description=row.description, likelihood=row.likelihood, mitigation=row.mitigation,
             impact="AA risk", evidence_ids=[row.evidence_id]) for row in checkpoint.project.aa_risks
    ]
    seen = set()
    for result in engineering_results(checkpoint):
        for finding in result.findings:
            identity = (finding.rule_id, finding.id)
            if identity in seen or finding.severity == "info":
                continue
            seen.add(identity)
            facts = []
            if finding.expected:
                facts.append(f"Expected {finding.expected}.")
            if finding.observed:
                facts.append(f"Observed {finding.observed}.")
            affected = [*finding.affected_milestones, *finding.affected_material_ids, *finding.affected_fields]
            if affected:
                facts.append(f"Affects {', '.join(dict.fromkeys(affected))}.")
            risks.append(Risk(
                description=" ".join([f"{finding.rule_id} · {finding.message}", *facts]),
                impact=finding.severity, evidence_ids=finding.evidence_ids,
                mitigation=" ".join(finding.resolution_options) or "Review with Group 2.",
            ))
    if validation_state(checkpoint) != "feasible":
        risks.append(Risk(
            description="Complete engineering feasibility has not been established.",
            impact="Schedule, materials, and release readiness",
            mitigation="Resolve the remaining Group 2 constraints before accepting this forecast.",
        ))
    checkpoint.risks = risks


def record_reliability(checkpoint):
    checkpoint.reliability_note = "Reliability valuation is unavailable. This run used no ICE Calculator result."


def report_assessment(checkpoint):
    project = checkpoint.project
    results = checkpoint.results
    hours = results.hours.data if results.hours is not None else None
    schedule = results.schedule.data if results.schedule is not None else None
    guardrails = results.guardrails.data if results.guardrails is not None else None
    materials = results.material.data if results.material is not None else None
    feasibility = validation_state(checkpoint)
    phases = schedule.phase_hours if schedule and schedule.phase_hours else hours.phase_hours if hours else {}
    published = schedule.milestones if schedule else {}
    milestones = {}
    if guardrails:
        for deadline in guardrails.deadlines:
            milestones[deadline.milestone_id] = Milestone(
                name=deadline.milestone_id, requested=deadline.requested,
                internal_target=deadline.internal_target,
                external_forecast=published.get(deadline.milestone_id),
                status="Group 2 guardrail",
                notes=f"Latest allowable date {deadline.latest:%Y-%m-%d}." if deadline.latest else "",
            )
    for name, value in published.items():
        if name not in milestones:
            milestones[name] = Milestone(name=name, external_forecast=value, status="Group 2 calculation")
    assumptions = [*checkpoint.diagnostics]
    if checkpoint.reliability_note:
        assumptions.append(checkpoint.reliability_note)
    for result in engineering_results(checkpoint):
        assumptions.extend(result.limitations)
    if checkpoint.proposal:
        assumptions.extend(checkpoint.proposal.assumptions)
    forecast = ForecastResult(
        input_fingerprint=project.input_identity(),
        provider_version=results.rules.provider_version,
        rule_version=checkpoint.rule_snapshot.version,
        status="demo" if checkpoint.demo else "available",
        schedule_status=f"Engineering feasibility {feasibility}",
        schedule_buffer_days=checkpoint.rule_snapshot.internal_reserve_days,
        recommended_start=schedule.kickoff if schedule else None,
        critical_path_drivers=schedule.critical_drivers if schedule else [],
        milestones=list(milestones.values()),
        phases=[Phase(name=name, hours=value) for name, value in phases.items()],
        hours=Hours(
            total=hours.expected if hours else None, low=hours.low if hours else None, high=hours.high if hours else None,
            phases=phases, notes=hours.labor_scope if hours else "", confidence=results.hours.status if hours else "Unavailable",
        ),
        materials=[
            MaterialResult(
                name=row.name, lead_weeks=row.lead_weeks, need_by=row.need_by, order_by=row.latest_order,
                buffered_order_by=row.preferred_order, status=materials.feasibility, notes=row.lead_source or "",
            )
            for row in materials.materials
        ] if materials else [],
        resources=[
            Resource(role=role, expected_load=f"{amount:g} hours per week", notes=f"Staffing basis {schedule.staffing_basis}")
            for role, amount in schedule.capacity_hours_per_week.items()
        ] if schedule else [],
        risks=checkpoint.risks,
        assumptions=list(dict.fromkeys(assumptions)),
        calculations=[calculation for result in engineering_results(checkpoint) for calculation in result.calculations],
        numeric_refs={"hours.total": results.hours.numeric_refs["expected"]} if hours else {},
    )
    history = results.historical
    assessment = TemplateWriter().draft(project, history, forecast)
    previous = checkpoint.draft_reports[-1] if checkpoint.draft_reports else None
    return AssessmentRun(
        run_id=uuid5(checkpoint.session_id, str(checkpoint.revision)).hex,
        parent_run_id=previous.run_id if previous else None,
        project=project, evidence=[*checkpoint.evidence, *history.evidence],
        issues=[], history=history, forecast=forecast, assessment=assessment,
        validation_errors=[], demo=checkpoint.demo,
        versions={"workflow": "segmented-1", "history": history.provider_version,
                  "forecast": forecast.provider_version},
    )


def save_draft(checkpoint, runs):
    if any(report.revision == checkpoint.revision for report in checkpoint.draft_reports):
        return
    record = report_assessment(checkpoint)
    folder = runs.root / "forecast-artifacts"
    pdf = None
    try:
        pdf = save_content(folder, render_pdf(record), "pdf").stem
    except BrowserError:
        checkpoint.diagnostics.append("PDF rendering requires a local Chrome or Chromium installation.")
    html = save_content(folder, render_report(record).encode("utf-8"), "html")
    # Preserve the full checked operation envelopes alongside the report view.
    payload = json.dumps({
        "assessment": record.model_dump(mode="json"), "session": checkpoint.model_dump(mode="json"),
    }, indent=2).encode("utf-8")
    data = save_content(folder, payload, "json")
    checkpoint.draft_reports.append(DraftReport(
        revision=checkpoint.revision, run_id=record.run_id, pdf=pdf,
        html=html.stem, json_sha256=data.stem,
    ))
