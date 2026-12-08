"""Check a dated plan against the checked December inputs and deadlines."""
from group2_forecasting import pilot

from ...contracts.group2 import Finding, Verdict
from . import conductors, permitting
from .scheduling import DESIGN_MILESTONES, independent_review, proposal_issue


def date_finding(key, milestone, limit, observed, *, rule_id, evidence_id, fields, resolution, reserve=False,
                 proposed=False):
    gap = (observed - limit).days
    days = "day" if gap == 1 else "days"
    if reserve:
        message = f"{milestone} uses {gap} calendar {days} of its internal design reserve."
    else:
        subject = "Proposed" if proposed else "Forecast"
        message = f"{subject} {milestone} is {gap} calendar {days} after its required date."
    return Finding(id=key, rule_id=rule_id, kind="guideline" if reserve else "infeasible",
        severity="warning" if reserve else "blocker", message=message, expected=limit.isoformat(),
        observed=observed.isoformat(), affected_fields=fields, affected_milestones=[milestone],
        evidence_ids=[evidence_id] if evidence_id else [], resolution_options=[resolution])


def deadline_findings(request, milestones, tasks, design_evidence, start_evidence, permit_requirements):
    project, guardrails = request.project, request.guardrails.data
    reviewed_permits = {permit.name for permit in permit_requirements}
    ifc_permit = any(permit.needed_for == "ifc" for permit in permit_requirements)
    if guardrails:
        for deadline in guardrails.deadlines:
            name = deadline.milestone_id
            finish = milestones.get(name)
            if name == "External Target IFC":
                limit = deadline.requested
                fields = ["staff_resources", "target_ifc"]
                action = "Review engineering capacity or reconcile the external IFC commitment with project controls."
                if ifc_permit:
                    action = "Review engineering capacity and linked permit approvals with project controls."
            else:
                limit = deadline.latest
                fields = ["staff_resources", "construction_start", "proposed_milestones"]
                action = "Review staffing, task sequence, or the confirmed construction start."
            candidates = [value for value in (finish, deadline.requested) if value is not None]
            observed = max(candidates, default=None)
            if limit and observed and observed > limit:
                yield date_finding(f"deadline:{name}", name, limit, observed, rule_id=deadline.rule_id,
                                   evidence_id=design_evidence, fields=fields, resolution=action,
                                   proposed=observed != finish)
            elif finish and deadline.internal_target and finish > deadline.internal_target:
                yield date_finding(f"reserve:{name}", name, deadline.internal_target, finish, rule_id=deadline.rule_id,
                                   evidence_id=design_evidence, fields=fields, resolution=action, reserve=True)
            elif finish and deadline.requested and finish > deadline.requested:
                yield Finding(id=f"requested-date:{name}", rule_id=deadline.rule_id, kind="guideline",
                    severity="warning", message=f"{name} is forecast after its requested milestone date.",
                    expected=deadline.requested.isoformat(), observed=finish.isoformat(), affected_fields=fields,
                    affected_milestones=[name], evidence_ids=[design_evidence], resolution_options=[action])
        for name, required in guardrails.permitting_deadlines.items():
            if name in reviewed_permits:
                continue
            finish = milestones.get(name) or tasks.get(name)
            if finish and finish > required:
                yield date_finding(f"permit:{name}", name, required, finish, rule_id="schedule-permit-deadline",
                    evidence_id=None, fields=["permitting", "staff_resources", "proposed_milestones"],
                    resolution="Review the permit sequence and confirm the required date with the permitting team.")
            elif not finish:
                yield Finding(id=f"permit-undated:{name}", rule_id="schedule-permit-deadline", kind="missing_required",
                    severity="warning", message=f"The permit requirement for {name} has no dated task.",
                    affected_fields=["permitting", "proposed_milestones"], affected_milestones=[name],
                    resolution_options=["Link the permit requirement to a dated task before relying on the forecast."])

    start = project.confirmed_start
    if start and start == project.construction_start:
        ifc = max((value for value in (milestones.get("External Target IFC"), project.target_ifc) if value), default=None)
        if ifc and ifc > start:
            yield date_finding("ifc-after-construction", "External Target IFC", start, ifc,
                rule_id=pilot.START_RULE["id"], evidence_id=start_evidence,
                fields=["staff_resources", "construction_start", "target_ifc"],
                resolution="Align the IFC release and confirmed construction start with the project manager.")

    dated = [(name, milestones[name]) for name in DESIGN_MILESTONES if name in milestones]
    for (before_name, before_date), (after_name, after_date) in zip(dated, dated[1:]):
        if before_date > after_date:
            yield Finding(id=f"milestone-sequence:{after_name}", rule_id="schedule-dependencies", kind="invalid_proposal",
                severity="blocker", message=f"{after_name} is scheduled before {before_name}.",
                affected_milestones=[before_name, after_name], expected=f"{after_name} on or after {before_date}",
                observed=after_date.isoformat(), recoverable_by_agent=True,
                resolution_options=["Link the engineering phases in their required order and recalculate."])

    release = milestones.get("External Target IFC")
    for task in request.proposal.tasks:
        review = tasks.get(task.task_id)
        if independent_review(task) and release and review and release < review:
            yield Finding(id=f"review-after-ifc:{task.task_id}", rule_id="schedule-dependencies", kind="invalid_proposal",
                severity="blocker", message="IFC is scheduled before independent checking finishes.",
                expected=f"IFC on or after {review}", observed=release.isoformat(),
                affected_milestones=["External Target IFC"], recoverable_by_agent=True,
                resolution_options=["Link IFC release to the completion of independent checking and recalculate."])


def validate(request, calculation, evidence, permit_requirements):
    if request.schedule.data != calculation.data or request.schedule.status != calculation.status:
        finding = proposal_issue("The supplied schedule differs from the calculation for these inputs.")
        return dict(data=Verdict(feasibility="unknown"), status="partial", findings=[finding],
                    limitations=["Recalculate the schedule for the exact reviewed proposal before validation."])

    findings = list(calculation.findings)
    data = calculation.data
    findings.extend(deadline_findings(request, data.milestones, {task.task_id: task.finish for task in data.tasks},
                                      evidence["design"], evidence["start"], permit_requirements))
    permit_findings = list(permitting.review_approvals(request.project, permit_requirements, evidence.get("permits")))
    findings.extend(permit_findings)
    for finding in request.materials.findings:
        if finding.kind == "infeasible" and finding.severity == "blocker":
            findings.append(finding.model_copy(update={"calculation_ids": [], "evidence_ids": [evidence["materials"]]}))
    if any(finding.kind == "infeasible" and finding.severity == "blocker" for finding in findings):
        return dict(data=Verdict(feasibility="infeasible"), status="available", findings=findings)

    limitations = []
    for name in ("hours", "guardrails", "materials", "schedule"):
        result = getattr(request, name)
        if result.status != "available" or any(finding.severity == "blocker" for finding in result.findings):
            limitations.append(f"Complete the {name} inputs and resolve any blockers.")
    if data.order_prerequisite != "feasible":
        limitations.append("Confirm material readiness for the construction start.")
    if any(name not in data.milestones for name in DESIGN_MILESTONES):
        limitations.append("Calculate the 30% design, 60% design and IFC milestones to establish feasibility.")
    conductor = request.conductor
    selected_id = request.project.conductor.selected_candidate_id if request.project.conductor else None
    if (conductor is not None or request.project.conductor is not None) and (
            conductor is None or conductor.status != "available" or conductor.data is None
            or not conductors.ready_for_forecast(conductor.data, selected_id)
            or any(finding.severity == "blocker" for finding in conductor.findings)):
        limitations.append("Resolve the conductor assessment before confirming overall engineering feasibility.")
    if permit_findings or any(finding.id.startswith("permit-undated:") or finding.severity == "blocker" for finding in findings):
        limitations.append("Resolve the remaining schedule dependencies.")
    return dict(data=Verdict(feasibility="unknown" if limitations else "feasible"),
                status="partial" if limitations else "available", findings=findings, limitations=limitations)
