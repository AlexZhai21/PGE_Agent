"""Schedule the reviewed December work plan on the supplied resource calendar."""
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from graphlib import CycleError, TopologicalSorter
from math import isclose

from group2_forecasting.workdays import DAY, allocate_effort, is_workday

from ...contracts.group2 import Finding, Schedule, ScheduledTask
from . import permitting
from .conductors import HOURS_ADDER, REVIEW_TASK


HOURS_PER_DAY = 8
CALCULATION_WINDOW = timedelta(weeks=260)
TASK_MILESTONES = {
    "design_30": "30% Design Complete",
    "design_60": "60% Design Complete",
    "ifc": "External Target IFC",
}
DESIGN_MILESTONES = tuple(TASK_MILESTONES.values())
PHASE_MILESTONES = {
    "30% design": DESIGN_MILESTONES[0],
    "30% design complete": DESIGN_MILESTONES[0],
    "60% design and estimate": DESIGN_MILESTONES[1],
    "60% design complete": DESIGN_MILESTONES[1],
    "ifc release": DESIGN_MILESTONES[2],
    "external target ifc": DESIGN_MILESTONES[2],
}
SCHEDULE_BASIS = (
    "Reviewed task order, effort and staffing. Uses Monday through Friday, eight hours per full-time worker per day, "
    "and the supplied availability dates. Reported weekly capacity is nominal. IFC release respects entered "
    "approval dates for permits linked to it."
)


@dataclass
class ScheduleCalculation:
    data: Schedule
    findings: list[Finding]

    @property
    def status(self):
        return "partial" if self.findings else "available"


def proposal_issue(reason):
    return Finding(id="schedule-proposal", rule_id="schedule-dependencies", kind="invalid_proposal", severity="blocker",
                   message=reason, recoverable_by_agent=True,
                   resolution_options=["Submit a task plan with unique IDs and valid prerequisites using the reviewed inputs."])


def dependencies_for(proposal, guardrails):
    dependencies = {task.task_id: list(task.prerequisites) for task in proposal.tasks}
    if not dependencies or len(dependencies) != len(proposal.tasks):
        raise ValueError("The task plan requires unique, nonempty task IDs.")
    if any(not (task.task_id.strip() and task.phase.strip()) for task in proposal.tasks):
        raise ValueError("Each task needs an ID and a phase name.")
    if guardrails:
        for task_id, parents in guardrails.prerequisites.items():
            if task_id not in dependencies:
                raise ValueError(f"The plan is missing required task {task_id}.")
            dependencies[task_id].extend(parents)
    for task_id, parents in dependencies.items():
        missing = set(parents) - dependencies.keys()
        if missing:
            raise ValueError(f"Task {task_id} has unknown prerequisites: {', '.join(sorted(missing))}.")
    order = tuple(TopologicalSorter(dependencies).static_order())
    return order, dependencies


def task_effort(tasks, hours):
    supplied = dict(hours.phase_hours) if hours else {}
    if hours and HOURS_ADDER in hours.adders:
        review = next((task for task in tasks if task.task_id == REVIEW_TASK), None)
        if review and review.phase not in supplied:
            supplied.setdefault(review.task_id, hours.adders[HOURS_ADDER])
    phase_counts = defaultdict(int)
    for task in tasks:
        phase_counts[task.phase] += 1
    effort, used = {}, set()
    for task in tasks:
        key = task.task_id if task.task_id in supplied else task.phase
        if key not in supplied or (key != task.task_id and phase_counts[key] != 1):
            continue
        effort[task.task_id] = supplied[key]
        used.add(key)
    if not supplied:
        return {}, "Supply explicit work-package hours from the engineering estimate."
    if used != supplied.keys() or len(used) != len(effort):
        return {}, "Reconcile engineering hours to one task ID or unique phase name per work package."
    total = sum(effort.values())
    if total > hours.expected + 0.01 or (
            len(effort) == len(tasks) and not isclose(total, hours.expected, rel_tol=0, abs_tol=0.01)):
        return {}, "Reconcile the work-package hours to the total engineering estimate."
    if len(effort) != len(tasks):
        missing = ", ".join(task.phase for task in tasks if task.task_id not in effort)
        return effort, f"Supply the remaining work-package hours for {missing}."
    return effort, None


def daily_hours(resource):
    return resource.count * Decimal(str(resource.fraction_fte)) * HOURS_PER_DAY


def staffing_impact(origin, order, dependencies, tasks):
    pending = {origin}
    for task_id in order:
        if pending.intersection(dependencies[task_id]):
            pending.add(task_id)
    milestones = list(dict.fromkeys(milestone_for(tasks[task_id]) for task_id in order if task_id in pending))
    return milestones, f"Forecast dates for {', '.join(milestones)} remain pending until the task is staffed."


def staffing_issue(task, milestones, impact):
    role = "a qualified independent checker" if independent_review(task) else "one eligible design role"
    return Finding(id=f"staffing:{task.task_id}", rule_id="schedule-resource-capacity", kind="missing_required",
                   severity="warning", message=f"Assign {role} to {task.phase}. {impact}", affected_fields=["staff_resources"],
                   affected_milestones=milestones,
                   resolution_options=[f"Confirm availability for {role} and assign the work in the staffing plan."])


def milestone_for(task):
    return TASK_MILESTONES.get(task.task_id) or PHASE_MILESTONES.get(task.phase.strip().casefold(), task.phase)


def independent_review(task):
    return task.task_id == "final_review" or task.phase.strip().casefold() == "final design and qc"


def next_workday(day):
    while not is_workday(day):
        day += DAY
    return day


def permitted_finish(finish, gate, drivers):
    if gate and gate > finish:
        release = next_workday(gate)
        drivers.append(f"Permit approval moves IFC release from {finish} to {release}.")
        return release
    return finish


def choose_pool(task, pools):
    review = independent_review(task)
    options = [role for role, resources in pools.items()
               if all((resource.independent_qc is True) == review for resource in resources)]
    if task.role:
        role = task.role.strip().casefold()
        if role in options:
            return role
    elif len(options) == 1:
        return options[0]
    return None


def reserve_work(start, horizon, hours, resources, used):
    dated_capacity = [(resource, daily) for resource in resources if (daily := daily_hours(resource)) > 0]
    if not dated_capacity:
        return {}, hours, True
    end_dates = [resource.available_until for resource, _ in dated_capacity]
    end = min(horizon, max(end_dates)) if all(end_dates) else horizon

    def spare(day):
        available = [(resource, daily) for resource, daily in dated_capacity
                     if (resource.available_from is None or resource.available_from <= day)
                     and (resource.available_until is None or day <= resource.available_until)]
        if used.get(day) and any(resource.parallel_work_allowed is not True for resource, _ in available):
            return Decimal(0)
        return max(sum(daily for _, daily in available) - used.get(day, 0), 0)

    allocations, left = allocate_effort(start, end, hours, spare)
    if not left:
        for day, amount in allocations.items():
            used[day] = used.get(day, 0) + amount
    return allocations, left, all(end_dates) and max(end_dates) <= horizon


def calculate(request, permit_requirements=()):
    project, proposal = request.project, request.proposal
    order_status = request.materials.data.feasibility if request.materials.data else "unknown"
    base = Schedule(tasks=[], order_prerequisite=order_status)
    if (proposal.staffing != project.staff_resources or proposal.proposed_dates != project.proposed_milestones
            or proposal.phase_hours is not None):
        reason = "Use reviewed staffing and dates and take work-package hours from the Group 2 estimate."
        return ScheduleCalculation(base, [proposal_issue(reason)])
    try:
        order, dependencies = dependencies_for(proposal, request.guardrails.data)
    except CycleError:
        return ScheduleCalculation(base, [proposal_issue("The plan has a cycle in its task prerequisites.")])
    except ValueError as exc:
        return ScheduleCalculation(base, [proposal_issue(str(exc))])

    effort, effort_issue = task_effort(proposal.tasks, request.hours.data)
    findings = []
    if effort_issue:
        findings.append(Finding(id="phase-effort", rule_id="schedule-work-package-hours", kind="missing_required",
            severity="warning", message=effort_issue, resolution_options=["Obtain the scoped hours from Group 2."]))
    pools = defaultdict(list)
    for resource in proposal.staffing:
        pools[resource.role.strip().casefold()].append(resource)
    weekly = {resources[0].role: float(sum(daily_hours(resource) for resource in resources) * 5)
              for resources in pools.values()}
    used = {role: {} for role in pools}
    tasks = {task.task_id: task for task in proposal.tasks}
    dated, by_phase, drivers = {}, defaultdict(float), []
    anchor = max(request.as_of, project.project_start or request.as_of)
    horizon = anchor + CALCULATION_WINDOW
    ifc_approvals = [permitting.approval_date(permit) for permit in permit_requirements
                     if permit.needed_for == "ifc"]
    ifc_gate = max(filter(None, ifc_approvals), default=None)
    for task_id in order:
        task = tasks[task_id]
        parents = dependencies[task_id]
        if task_id not in effort or any(parent not in dated for parent in parents):
            continue
        hours = Decimal(str(effort[task_id]))
        last = max((dated[parent].finish for parent in parents), default=None)
        gate = ifc_gate if milestone_for(task) == DESIGN_MILESTONES[-1] else None
        if hours == 0:
            event = permitted_finish(last or next_workday(anchor), gate, drivers)
            dated[task_id] = ScheduledTask(task_id=task_id, start=event, finish=event, workdays=0)
            continue
        role = choose_pool(task, pools)
        if role is None:
            milestones, impact = staffing_impact(task_id, order, dependencies, tasks)
            findings.append(staffing_issue(task, milestones, impact))
            continue
        ready = next_workday(last + DAY if last else anchor)
        resources = pools[role]
        allocations, left, exhausted = reserve_work(ready, horizon, hours, resources, used[role])
        if left:
            milestones, impact = staffing_impact(task_id, order, dependencies, tasks)
            role_name = resources[0].role
            findings.append(Finding(id=f"capacity:{task_id}", rule_id="schedule-resource-capacity",
                kind="infeasible" if exhausted else "data_uncertainty", severity="blocker" if exhausted else "warning",
                message=f"{task.phase} has {float(left):g} hours beyond the {role_name} capacity in the entered window. {impact}",
                expected=f"{float(hours):g} hours", observed=f"{float(hours - left):g} hours available",
                affected_fields=["staff_resources"], affected_milestones=milestones,
                resolution_options=[f"Extend coverage or assign qualified staff to provide at least {float(left):g} "
                                    f"additional productive hours for {role_name}."]))
            continue
        start = min(allocations)
        finish = permitted_finish(max(allocations), gate, drivers)
        dated[task_id] = ScheduledTask(task_id=task_id, start=start, finish=finish, workdays=len(allocations))
        if start > ready:
            drivers.append(f"{resources[0].role} availability sets the start of {task.phase} at {start}.")

    milestones = {}
    incomplete = {milestone_for(task) for task in proposal.tasks if task.task_id not in dated}
    for task_id, timing in dated.items():
        task = tasks[task_id]
        milestone = milestone_for(task)
        if milestone not in incomplete:
            milestones[milestone] = max(timing.finish, milestones.get(milestone, timing.finish))
        parents = dependencies[task_id]
        if milestone in DESIGN_MILESTONES and parents:
            last = max(dated[parent].finish for parent in parents)
            controlling = ", ".join(tasks[parent].phase for parent in parents if dated[parent].finish == last)
            drivers.append(f"{milestone} follows {controlling}, forecast to finish on {last}.")
    if not effort_issue:
        for task in proposal.tasks:
            by_phase[task.phase] += effort[task.task_id]
    data = Schedule(kickoff=min((task.start for task in dated.values()), default=None), tasks=list(dated.values()),
                    milestones=milestones, phase_hours=dict(by_phase), capacity_hours_per_week=weekly,
                    staffing_basis="proposed" if weekly else "unknown", critical_drivers=drivers,
                    order_prerequisite=order_status)
    return ScheduleCalculation(data, findings)
