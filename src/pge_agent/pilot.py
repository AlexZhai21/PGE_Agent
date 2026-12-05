"""Translate reviewed intake to the Group 2 December pilot and record the calculation basis."""
from group2_forecasting import pilot as rules

from .models import Calculation, ForecastResult, MaterialResult, Milestone, Risk, fingerprint
from .validation import quantitative_values


def supports_line(project):
    kind = project.project_type.casefold()
    return not any(x in kind for x in ("substation", "mpac")) and any(
        x in kind for x in ("t-line", "transmission line", "pole replacement", "reconductor", "line rebuild"))


class PilotForecaster:
    def forecast(self, project, history):
        result = ForecastResult(input_fingerprint=fingerprint(project), provider_version="group2-pilot-1",
                                status="unavailable", rule_version=rules.POLICY)
        for row in project.aa_risks:
            result.risks.append(Risk(description=row.description, likelihood=row.likelihood,
                                     mitigation=row.mitigation, impact="Documented in AA", evidence_ids=[row.evidence_id]))
        if not supports_line(project):
            result.assumptions.append("Confirm a supported transmission-line project type to calculate a pole forecast.")
            return result
        basis = {}
        if project.affected_locations is not None:
            value, rate = rules.location_estimate(project.affected_locations, project.interface)
            result.hours.total = value
            result.hours.notes = f"{project.affected_locations} affected locations × {rate:g} hours/location ({project.interface or 'provisional'})."
            basis["hours.total"] = result.hours.notes
        else:
            result.next_steps.append("Confirm the number of locations in the authorized work scope for an hours estimate.")
        result.resource_overview = "Compare forecast hours with available engineering capacity before assigning internal or vendor work."
        if result.hours.total is not None and project.available_engineering_hours is not None:
            gap = result.hours.total - project.available_engineering_hours
            result.resource_overview = (f"Review vendor support or additional internal capacity for a {gap:g}-hour shortfall."
                if gap > 0 else "The entered internal hours cover the planning estimate.")
        if history.comparables:
            result.hours.notes += f" {len(history.comparables)} historical comparisons are available for engineer review."
        start = project.confirmed_start
        if start is None or start != project.construction_start:
            result.next_steps.append("Confirm the current construction start against the project manager’s schedule.")
        else:
            deadlines = rules.design_deadlines(start, project.complexity)
            if deadlines:
                result.schedule_buffer_days = rules.TARGET_BUFFER.days
                basis["schedule_buffer_days"] = "Six calendar weeks between each design deadline and its internal target."
            else:
                result.next_steps.append("Confirm standard or high complexity, or provide approved design offsets.")
            if project.target_ifc:
                deadlines["External Target IFC"] = project.target_ifc
            for name, deadline in deadlines.items():
                is_ifc = name == "External Target IFC"
                target = None if is_ifc else deadline - rules.TARGET_BUFFER
                proposal = project.proposed_milestones.get(name, deadline)
                issue = rules.validate_milestone(name, proposal, deadline)
                status = "Planning deadline"
                if name in project.proposed_milestones:
                    status = "Uses design reserve" if target and proposal > target else "Within target"
                result.milestones.append(Milestone(name=name, requested=project.target_ifc if is_ifc else project.proposed_milestones.get(name),
                    internal_target=target, external_forecast=proposal, status="Rule violation" if issue else status,
                    notes=f"Latest permissible date {deadline}."))
                if issue:
                    result.risks.append(Risk(description=issue[0], impact=name, mitigation=issue[1]))
                basis[name] = ("External IFC date supplied by the project team." if is_ifc else
                    f"{project.complexity.title()} design deadline {deadline} from construction start {start}. Internal target {target} includes six weeks of reserve.")
                if name in project.proposed_milestones:
                    basis[name] += f" Engineer proposed {proposal}."
            for earlier, later in zip(result.milestones, result.milestones[1:]):
                if earlier.external_forecast > later.external_forecast and "Rule violation" not in (earlier.status, later.status):
                    later.status = "Sequence conflict"
                    result.risks.append(Risk(description=f"{later.name} falls before {earlier.name}.",
                        impact=later.name, mitigation="Review the milestone sequence and proposed dates."))
            for name in sorted(project.proposed_milestones.keys() - deadlines.keys()):
                result.risks.append(Risk(description=f"No validated deadline is available for {name}.",
                    impact=name, mitigation="Confirm the milestone mapping and applicable planning rule."))
            for item in project.materials:
                need, order, receipt = rules.material_timing(start, item)
                late = receipt is not None and receipt > need
                status = "Late delivery" if late else ("Within target" if receipt else "Confirm lead time and order date")
                result.materials.append(MaterialResult(name=item.name, need_by=need, order_by=order,
                    lead_weeks=item.lead_weeks, status=status, notes=f"Expected receipt: {receipt or 'unknown'}"))
                if late:
                    result.risks.append(Risk(description=f"{item.name} would arrive {receipt}, after the on-site target {need}.",
                        impact="Construction readiness", mitigation=f"Order by {order} or review a later construction start."))
            result.schedule_status = "Review flagged risks" if result.risks else "Partial planning targets; verify capacity and supplier commitments."
        result.assumptions.append("Six-week design targets are provisional. An additional IFC buffer requires confirmation.")
        if project.target_ifc is None:
            result.next_steps.append("Supply the external IFC date for IFC-specific planning.")
        if result.hours.total is not None or result.materials or result.milestones:
            result.status = "available"
        if result.status == "available" and not result.next_steps:
            result.next_steps.append("Review the calculated targets, supplier commitments and staffing before issuing the forecast.")
        for path, value in quantitative_values(result).items():
            section = path.split(".")
            description = basis.get(path, "")
            if section[0] == "milestones":
                description = basis[result.milestones[int(section[1])].name]
            if section[0] == "materials":
                item = project.materials[int(section[1])]
                description = f"{item.name}: construction {start} less 30 weeks or earlier site need; order deadline subtracts {item.lead_weeks} supplied lead weeks."
            unit = {"hours": "hours", "schedule_buffer_days": "days"}.get(section[0], "date")
            if path.endswith("lead_weeks"):
                unit = "weeks"
            result.calculations.append(Calculation(calculation_id=path, value=value, unit=unit, description=description))
            result.numeric_refs[path] = path
        return result
