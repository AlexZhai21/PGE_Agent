"""Evaluate permit approval dates supplied by the engineer."""
from ...contracts.group2 import Finding


RULE_ID = "schedule-permit-deadline"
MILESTONES = {"ifc": "External Target IFC", "construction_start": "Construction start"}


def approval_date(permit):
    return permit.confirmed_approval or permit.forecast_approval


def required_date(project, permit):
    milestone_date = project.target_ifc
    if permit.needed_for == "construction_start":
        milestone_date = project.confirmed_start if project.confirmed_start == project.construction_start else None
    return min((day for day in (permit.required_by, milestone_date) if day is not None), default=None)


def review_approvals(project, requirements, evidence_id):
    for permit in requirements:
        milestone = MILESTONES[permit.needed_for]
        gate = "IFC release" if permit.needed_for == "ifc" else "construction start"
        approval, deadline = approval_date(permit), required_date(project, permit)
        fields = []
        fixes = [f"Ask the permitting lead to confirm approval for {permit.name} by the required date.",
                 "Update the Group 2 permit record and recheck the forecast."]
        details = dict(rule_id=RULE_ID, affected_fields=fields, affected_milestones=[milestone],
                       evidence_ids=[evidence_id], resolution_options=fixes)
        if approval and deadline and approval > deadline:
            confirmed = permit.confirmed_approval is not None
            late_days = (approval - deadline).days
            day_unit = "day" if late_days == 1 else "days"
            impact = f"Under the entered approval date, {gate} can proceed from {approval} at the earliest for this permit."
            if permit.required_by is None or approval <= permit.required_by:
                if permit.needed_for == "construction_start":
                    fields.append("construction_start")
                    fixes.append(f"Review a construction start on or after {approval} with the project manager.")
                else:
                    fields.append("target_ifc")
                    fixes.append("Review the permit dependency and IFC commitment with project controls.")
            else:
                impact = f"Resolve the independent approval deadline before confirming readiness for {gate}."
                fixes.append("Verify the independent approval deadline with the permitting lead.")
            yield Finding(id=f"permit-late:{permit.name}", kind="infeasible" if confirmed else "guideline",
                severity="blocker" if confirmed else "warning",
                message=f"{permit.name} {'confirmed' if confirmed else 'forecast'} approval is "
                        f"{late_days} calendar {day_unit} after the required date. {impact}",
                expected=deadline.isoformat(), observed=approval.isoformat(), **details)
        elif not deadline or not permit.confirmed_approval:
            missing = "the approval deadline" if not deadline else "agency approval timing"
            if not deadline:
                fields.append("target_ifc" if permit.needed_for == "ifc" else "construction_start")
            yield Finding(id=f"permit-pending:{permit.name}", kind="missing_required", severity="warning",
                message=f"Confirm {missing} for {permit.name}. {milestone} remains conditional on reviewed permit timing.",
                expected=deadline.isoformat() if deadline else None,
                observed=approval.isoformat() if approval else None, **details)
