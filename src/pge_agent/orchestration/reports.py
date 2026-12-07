"""Persist draft artifacts from checked provider results and reviewed inputs."""

import json
from uuid import uuid5

from playwright.sync_api import Error as BrowserError

from ..adapters import TemplateWriter
from ..models import AssessmentRun, ForecastResult, Hours, MaterialResult, Milestone, Phase, Resource, Risk
from ..contracts.group1 import HistoricalEvidence
from ..contracts.group2 import EngineeringEvidence
from ..models import EvidenceItem
from ..validation import input_issues, validate_results
from ..intake import DocumentParser
from ..pdf_review import render_pdf
from ..reporting import render_report
from ..storage import save_content
from .state import DraftReport, SessionProject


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
    risks.extend(Risk(description=row.description, likelihood=row.likelihood, impact=row.impact,
                      mitigation=" ".join(filter(None, [
                          row.mitigation, f"Action: {row.action}" if row.action else "",
                          f"Status: {row.status}" if row.status else "", f"Category: {row.category}" if row.category else ""
                      ])))
                 for row in checkpoint.project.risk_register)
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


class SessionAssessment(AssessmentRun):
    project: SessionProject
    evidence: list[EvidenceItem | HistoricalEvidence | EngineeringEvidence]


def report_refs(results, milestones, phases):
    refs = {}
    def bind(output, result, field):
        if result and field in result.numeric_refs:
            refs[output] = result.numeric_refs[field]

    bind("schedule_buffer_days", results.rules, "internal_reserve_days")
    bind("recommended_start", results.schedule, "kickoff")
    for output, field in (("total", "expected"), ("low", "low"), ("high", "high")):
        bind(f"hours.{output}", results.hours, field)
    phase_source = results.schedule if results.schedule and results.schedule.data and results.schedule.data.phase_hours else results.hours
    for i, name in enumerate(phases):
        for output in (f"phases.{i}.hours", f"hours.phases.{name}"):
            bind(output, phase_source, f"phase_hours.{name}")
    deadlines = results.guardrails.data.deadlines if results.guardrails and results.guardrails.data else []
    deadline_indices = {d.milestone_id: i for i, d in enumerate(deadlines)}
    for i, name in enumerate(milestones):
        if name in deadline_indices:
            for field in ("requested", "internal_target"):
                bind(f"milestones.{i}.{field}", results.guardrails, f"deadlines.{deadline_indices[name]}.{field}")
        bind(f"milestones.{i}.external_forecast", results.schedule, f"milestones.{name}")
    if results.material and results.material.data:
        for i, _ in enumerate(results.material.data.materials):
            for dest, src in (("lead_weeks","lead_weeks"), ("need_by","need_by"), ("order_by","latest_order"), ("buffered_order_by","preferred_order")):
                bind(f"materials.{i}.{dest}", results.material, f"materials.{i}.{src}")
    return refs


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
        numeric_refs=report_refs(results, milestones, phases),
    )
    history = results.historical
    assessment = TemplateWriter().draft(project, history, forecast)
    previous = checkpoint.draft_reports[-1] if checkpoint.draft_reports else None
    evidence = [*checkpoint.evidence, *history.evidence]
    for result in engineering_results(checkpoint):
        for item in result.evidence:
            if item not in evidence:
                evidence.append(item)
    issues = input_issues(project, checkpoint.evidence)
    errors = validate_results(project, history, forecast, assessment, evidence)
    errors.extend(issue.question for issue in issues if issue.kind == "conflict")
    return SessionAssessment(
        run_id=uuid5(checkpoint.session_id, str(checkpoint.revision)).hex,
        parent_run_id=previous.run_id if previous else None,
        project=project, evidence=evidence,
        issues=issues, history=history, forecast=forecast, assessment=assessment,
        validation_errors=errors, demo=checkpoint.demo,
        versions={"workflow": "segmented-1", "history": history.provider_version,
                  "forecast": forecast.provider_version},
    )


def save_draft(checkpoint, runs):
    if any(report.revision == checkpoint.revision for report in checkpoint.draft_reports):
        return
    record = report_assessment(checkpoint)
    if any(item.origin == "document" for item in record.evidence):
        pages = {}
        for digest in checkpoint.document_hashes:
            path = runs.root / "documents" / f"{digest}.pdf"
            if path.is_file():
                document = DocumentParser().parse(path.read_bytes(), checkpoint.aa_filename or path.name)
                if document.sha256 == digest:
                    pages.update({(document.document_id, page.page): page.text for page in document.pages})
        for item in record.evidence:
            if item.origin == "document" and (not item.original_text.strip() or item.original_text not in pages.get((item.document_id, item.page), "")):
                record.validation_errors.append(f"Evidence {item.evidence_id} does not resolve to its source page and excerpt.")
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
        integrity_errors=record.validation_errors, html=html.stem, json_sha256=data.stem,
    ))
