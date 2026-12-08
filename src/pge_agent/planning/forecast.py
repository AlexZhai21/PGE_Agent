"""Generate a proposal from a saved context, then calculate and validate its schedule."""

from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, ROUND_DOWN
from http.client import HTTPConnection
from math import ceil, isclose
from graphlib import TopologicalSorter, CycleError
from typing import Literal
from urllib.parse import urlsplit
import json
import os
import re

from pydantic import Field
from ..engineering.inputs import DesignPhase, DesignPreference, Input
from ..engineering.forecast_review import material_assessment, risk_register
from .prompts import HOSTED_PLAN, LOCAL_PLAN, SUMMARY, TIMING


Phase = Literal[
    "Scoping / Modeling",
    "30%",
    "60%",
    "IFC",
    "Construction Support",
    "Closeout / As-Built",
]
PHASE_LABELS = {
    "Scoping / Modeling": "Scoping / Modeling",
    "30%": "30% Design",
    "60%": "60% Design",
    "IFC": "90% / IFC",
    "Construction Support": "Construction Support",
    "Closeout / As-Built": "Closeout / As-Built",
}
POST_RELEASE = {"Construction Support", "Closeout / As-Built"}


class TaskDefinition(Input):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    phase: Phase
    activity: Literal[
        "general", "conductor assessment", "permit package", "material requirements"
    ] = "general"
    role: Literal["engineering", "independent QC"]
    order_materials: list[str] = Field(
        default_factory=list,
        description="Exact material names whose specifications this task finalizes before formal order.",
    )
    scope_quote: str | None = Field(
        default=None,
        description="For construction support or as-built work, quote the project scope that calls for it.",
    )
    after: list[str] = Field(default_factory=list)
    rationale: str = Field(min_length=1)


class Task(TaskDefinition):
    hours: float | None = Field(None, ge=0)


class WeightedTask(TaskDefinition):
    relative_effort: int | None = Field(
        None,
        gt=0,
        description="Relative effort for this project on a common scale. Null when unsupported.",
    )


class DesignTiming(Input):
    phase: DesignPhase
    preference: DesignPreference = Field(
        description="target uses the internal design target; continue schedules work after prerequisites; an ISO date requests a project-specific finish."
    )
    rationale: str = Field(min_length=1, pattern=r"\S")
    wait_evidence: str | None = Field(
        default=None, description="Verbatim project basis for a deliberate wait."
    )


class TimingChoices(Input):
    phases: list[DesignTiming] = Field(min_length=2, max_length=2)


class WorkPlan(Input):
    rationale: str = Field(min_length=1)
    alternatives: list[str] = Field(default_factory=list)
    walkdown_id: str = Field(
        default="walkdown",
        description="Exact task ID for 30% field walkdown and closure of comments before formal ordering.",
    )
    standards_id: str | None = Field(
        default=None,
        description="Exact task ID for advanced-conductor standards review, if applicable.",
    )
    proposed_engineers: int | None = Field(None, ge=1, le=100)
    proposed_reviewers: int | None = Field(None, ge=1, le=100)


class Proposal(WorkPlan):
    tasks: list[Task] = Field(min_length=3, max_length=40)
    design_timing: list[DesignTiming] = Field(default_factory=list, max_length=2)


class ForecastSummary(Input):
    engineering_plan: str = Field(min_length=1, max_length=450)
    engineering_hours: str = Field(min_length=1, max_length=450)
    material_action: str = Field(min_length=1, max_length=450)
    review_focus: str = Field(min_length=1, max_length=450)


class AllocationProposal(WorkPlan):
    tasks: list[WeightedTask] = Field(min_length=3, max_length=40)

    def allocate(self, context):
        reviewed = context["project"]["phase_hours"] or {}
        if (
            not any(t.phase == "Scoping / Modeling" for t in self.tasks)
            and not reviewed
        ):
            raise ValueError(
                "Assign detailed scoping/modeling to its own template category before the walkdown."
            )
        hours = dict(reviewed)
        remaining = Decimal(str(context["hours"]["total"])) - sum(
            Decimal(str(v)) for v in reviewed.values()
        )
        if remaining < 0:
            raise ValueError("Reviewed effort exceeds the project total.")
        open_tasks = [t for t in self.tasks if t.id not in reviewed]
        if open_tasks and all(t.relative_effort is not None for t in open_tasks):
            total_weight = sum(t.relative_effort for t in open_tasks)
            # Cumulative rounding preserves both the project total and all reviewed hours.
            cumulative = 0
            assigned = Decimal(0)
            for task in open_tasks:
                cumulative += task.relative_effort
                through = (
                    remaining
                    if cumulative == total_weight
                    else (remaining * cumulative / total_weight).quantize(
                        Decimal("0.01"), rounding=ROUND_DOWN
                    )
                )
                hours[task.id] = float(through - assigned)
                assigned = through
        return Proposal(
            **self.model_dump(exclude={"tasks"}),
            tasks=[
                Task(**t.model_dump(exclude={"relative_effort"}), hours=hours.get(t.id))
                for t in self.tasks
            ],
        )


def offline(context):
    project = context["project"]
    rows = [
        (
            "walkdown",
            "Scope, field walkdown and close comments",
            "30%",
            "engineering",
            [],
        ),
        (
            "design",
            "Refine design and prepare job estimate",
            "60%",
            "engineering",
            ["walkdown"],
        ),
    ]
    if context["guardrails"]["standards_review_before_final_qc"]:
        rows.append(
            (
                "standards",
                "Review selected conductor against standards",
                "IFC",
                "engineering",
                ["design"],
            )
        )
    rows.append(
        (
            "qc",
            "Independent final QC and release review",
            "IFC",
            "independent QC",
            [rows[-1][0]],
        )
    )
    hours = project["phase_hours"] or {}
    if context.get("previous_tasks") and hours:
        rows = [
            (t["id"], t["name"], t["phase"], t["role"], t["after"])
            for t in context["previous_tasks"]
        ]
    prior = {t["id"]: t for t in context.get("previous_tasks", [])}
    tasks = [
        Task(
            id=k,
            name=name,
            phase=p,
            activity=prior.get(k, {}).get("activity", "general"),
            order_materials=prior.get(k, {}).get("order_materials", []),
            scope_quote=prior.get(k, {}).get("scope_quote"),
            role=role,
            after=deps,
            hours=hours.get(k),
            rationale=(
                "Use the engineer-reviewed task allocation."
                if k in hours
                else "Engineering guidance identifies this activity. Its effort requires review."
            ),
        )
        for k, name, p, role, deps in rows
    ]
    return Proposal(
        tasks=tasks,
        walkdown_id=context.get("previous_walkdown_id", "walkdown"),
        standards_id=context.get("previous_standards_id"),
        rationale=f"Plan the {project['project_type']} from confirmed construction and design deadlines. "
        "Complete the walkdown and comments before formal procurement.",
        alternatives=[
            "Review an earlier walkdown or verified supplier commitment if procurement controls."
        ],
    )


def model_proposal(context, feedback):
    url = urlsplit(os.environ["PGE_LOCAL_MODEL_URL"])
    if (
        url.scheme != "http"
        or url.hostname not in ("localhost", "127.0.0.1", "::1")
        or url.username
        or url.password
    ):
        raise ValueError("The planner requires a loopback HTTP model endpoint.")
    body = dict(
        model=os.environ["PGE_LOCAL_MODEL"],
        messages=[
            dict(role="system", content=LOCAL_PLAN),
            dict(
                role="user",
                content=json.dumps(
                    dict(
                        context=context,
                        schema=Proposal.model_json_schema(),
                        feedback=feedback,
                    )
                ),
            ),
        ],
        response_format={"type": "json_object"},
    )
    conn = HTTPConnection(url.hostname, url.port, timeout=45)
    try:
        conn.request(
            "POST",
            url.path or "/v1/chat/completions",
            json.dumps(body),
            {"Content-Type": "application/json"},
        )
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"Local planner returned HTTP {response.status}.")
        payload = json.loads(response.read(1_000_000))
        proposal = Proposal.model_validate_json(
            payload["choices"][0]["message"]["content"]
        )
        return proposal
    finally:
        conn.close()


def design_staging(context):
    citations = {
        e["evidence_id"]: e
        for e in context["evidence"]
        if e["field"] == "aa_timing_constraints"
        and e.get("origin") == "document"
        and e.get("page")
    }
    return [
        (citations[p["evidence_id"]]["page"], p["text"])
        for p in context["project"].get("aa_passages", [])
        if p["section"] == "Design timing constraint"
        and p["evidence_id"] in citations
        and " ".join(p["text"].split())
        in " ".join(citations[p["evidence_id"]]["original_text"].split())
    ]


def schedule(context, proposal):
    project = context["project"]
    tasks = {t.id: t for t in proposal.tasks}
    walkdown = proposal.walkdown_id
    if (
        len(tasks) != len(proposal.tasks)
        or walkdown not in tasks
        or tasks[walkdown].phase != "30%"
    ):
        raise ValueError(
            f"walkdown_id {walkdown!r} must identify one unique 30% task; received {[(t.id, t.phase) for t in proposal.tasks]}."
        )
    if not {"30%", "60%", "IFC"}.issubset(t.phase for t in tasks.values()):
        raise ValueError("Include 30%, 60%, and IFC activities.")
    qc = [t for t in tasks.values() if t.role == "independent QC" and t.phase == "IFC"]
    if not qc:
        raise ValueError("Include independent final QC.")
    if any(dep not in tasks for t in tasks.values() for dep in t.after):
        raise ValueError("Unknown task dependency.")
    if len({item.phase for item in proposal.design_timing}) != len(
        proposal.design_timing
    ):
        raise ValueError("Choose a single timing preference per design phase.")
    try:
        order = list(
            TopologicalSorter({t.id: t.after for t in tasks.values()}).static_order()
        )
    except CycleError as exc:
        raise ValueError("Task dependencies contain a cycle.") from exc
    ancestors = {}
    for k in order:
        ancestors[k] = set(tasks[k].after)
        for dep in tasks[k].after:
            ancestors[k].update(ancestors[dep])
    design_tasks = {t.id for t in tasks.values() if t.phase not in POST_RELEASE}
    required = {k for k in design_tasks if tasks[k].role == "engineering"}
    if not any(required <= ancestors[t.id] for t in qc):
        raise ValueError("Final QC must follow all engineering work.")
    reviewed = project["phase_hours"] or {}
    scope_text = [
        project.get("scope") or "",
        *(
            p["text"]
            for p in project.get("aa_passages", [])
            if p["section"] == "Full project scope"
        ),
    ]
    scope_text = [" ".join(s.casefold().split()) for s in scope_text]
    for t in tasks.values():
        if t.phase in POST_RELEASE and t.id not in reviewed:
            quote = " ".join((t.scope_quote or "").casefold().split())
            if not quote or not any(quote in s for s in scope_text):
                raise ValueError(
                    f"{t.phase} needs a supporting quote in the project scope or reviewed task hours. Omit unsupported work."
                )
    if context["conductor"]["applicable"] is not True and any(
        (t.activity == "conductor assessment" or "conductor" in t.name.casefold())
        and t.id not in reviewed
        for t in tasks.values()
    ):
        raise ValueError(
            "Conductor work has no established scope. Omit that task and its hours; leave applicability for engineer review."
        )
    if any(k not in tasks or tasks[k].hours != v for k, v in reviewed.items()):
        raise ValueError("The proposal changed an engineer-reviewed allocation.")
    total = context["hours"]["total"]
    assigned = sum(t.hours or 0 for t in tasks.values())
    complete = all(t.hours is not None for t in tasks.values())
    if (
        assigned > total + 0.001
        or complete
        and not isclose(total, assigned, abs_tol=0.001)
    ):
        raise ValueError(
            f"Task allocation does not reconcile: proposed {assigned:g} hours; calculated total {total:g} hours. "
            "Adjust the unreviewed task hours and preserve a positive independent QC allocation."
        )
    standards = proposal.standards_id or "standards"
    if context["guardrails"]["standards_review_before_final_qc"] and (
        standards not in required or not any(standards in ancestors[t.id] for t in qc)
    ):
        raise ValueError(
            "Include the advanced-conductor standards review before independent final QC."
        )
    if any(t.hours == 0 for t in qc):
        raise ValueError("Independent final QC needs positive effort.")
    phases = {phase: i for i, phase in enumerate(PHASE_LABELS)}
    if any(
        phases[tasks[d].phase] > phases[t.phase]
        for t in tasks.values()
        for d in t.after
    ):
        raise ValueError("A task depends on a later design phase.")
    release = next((t.id for t in qc if design_tasks - {t.id} <= ancestors[t.id]), None)
    if release is None:
        raise ValueError(
            "A final independent QC and release task must follow every design activity through IFC."
        )
    # Prioritize the earlier phase among ready tasks, retaining the proposed sequence for ties.
    order.sort(key=lambda k: phases[tasks[k].phase])
    # The same links drive both passes. Separate role pools may overlap within a
    # phase, but approval of a later design stage cannot precede the earlier one.
    predecessors = {}
    prior_role = {}
    previous_phase, phase_group, current_phase = [], [], None
    for key in order:
        t = tasks[key]
        if current_phase != t.phase:
            previous_phase, phase_group, current_phase = phase_group, [], t.phase
        links = [*t.after, *previous_phase]
        if t.role in prior_role:
            links.append(prior_role[t.role])
        predecessors[key] = list(dict.fromkeys(links))
        prior_role[t.role] = key
        phase_group.append(key)
    deadlines = {
        m["phase"][:3]: date.fromisoformat(m["latest"])
        for m in context["guardrails"]["milestones"]
    }
    targets = {
        m["phase"][:3]: date.fromisoformat(m["target"])
        for m in context["guardrails"]["milestones"]
    }
    release_goal = min(
        project["confirmed_start"], project["target_ifc"] or project["confirmed_start"]
    )
    deadlines["IFC"] = date.fromisoformat(release_goal)
    holidays = set(project["holidays"] or [])
    day = timedelta(days=1)

    def working(value, direction=1):
        while value.weekday() >= 5 or value.isoformat() in holidays:
            value += day * direction
        return value

    def span(value, duration, direction):
        for _ in range(max(0, duration - 1)):
            value = working(value + day * direction, direction)
        return value

    confirmed = {
        "engineering": project["engineers"],
        "independent QC": project["reviewers"],
    }
    suggested = {
        "engineering": proposal.proposed_engineers,
        "independent QC": proposal.proposed_reviewers,
    }
    caps = {
        role: suggested[role] if count is None else count
        for role, count in confirmed.items()
    }
    fractions = {
        "engineering": project.get("engineering_allocation", 1),
        "independent QC": project.get("qc_allocation", 1),
    }
    durations = {}
    for key, t in tasks.items():
        capacity = (
            (caps[t.role] or 0)
            * fractions[t.role]
            * context["rules"]["calendar"]["hours_per_day"]
        )
        durations[key] = (
            ceil(t.hours / capacity) if t.hours is not None and capacity else None
        )
        if durations[key] is not None and durations[key] > 15000:
            raise ValueError("Task effort exceeds the supported scheduling horizon.")
    findings = list(context["unknowns"])
    assumptions = [
        f'AA page {page} gives this design timing condition: "{statement}" Verify it against the proposed dates.'
        for page, statement in design_staging(context)
    ]
    if project["holidays"] is None:
        assumptions.append(
            "Dates use a weekday calendar without project-specific holiday exclusions."
        )
    if not complete:
        findings.append(
            "Task allocation is incomplete. Review unallocated engineering hours."
        )
    elif any(t.id not in reviewed for t in tasks.values()):
        assumptions.append(
            "Task allocations are engineering estimates proposed for review with this forecast."
        )
    for role, count in confirmed.items():
        if count == 0:
            findings.append(f"No {role} staff are available for this project.")
        elif count is None:
            if caps[role]:
                assumptions.append(
                    f"Conditional staffing: {caps[role]} {role}, at {fractions[role]:.0%} allocation."
                )
            else:
                findings.append(
                    f"Confirm available {role} capacity to date the forecast."
                )
    available = date.fromisoformat(
        max(
            context["as_of"],
            project["available_from"] or context["as_of"],
            project.get("project_start") or context["as_of"],
        )
    )
    if not project["available_from"]:
        assumptions.append(
            f"The earliest staff availability assumed for scheduling is {available}."
        )
    order_gates = {m["name"]: [walkdown] for m in context["materials"]}
    for t in tasks.values():
        if t.activity == "material requirements" and (
            not t.order_materials or t.phase in POST_RELEASE
        ):
            raise ValueError(
                "Tag pre-order material requirements with the exact material names. Later bill-of-materials refinement is general design work."
            )
        if t.order_materials and (
            t.activity != "material requirements"
            or set(t.order_materials) - order_gates.keys()
        ):
            raise ValueError(
                "Only use known project material names for pre-order specifications."
            )
        for name in t.order_materials:
            if t.id != walkdown:
                order_gates[name].append(t.id)
    order_limits = {}
    for m in context["materials"]:
        if (
            m["formal_order_by"]
            and not m["confirmed_delivery"]
            and m["procurement"] != "ordered"
        ):
            deadline = date.fromisoformat(m["formal_order_by"])
            for key in order_gates[m["name"]]:
                order_limits[key] = min(order_limits.get(key, deadline), deadline)

    def backward(phase_limits):
        limits, starts = dict(order_limits), {}
        for key in reversed(order):
            t = tasks[key]
            bounds = [b for b in (limits.get(key), phase_limits.get(t.phase)) if b]
            if t.activity == "permit package" and project["permitting_deadline"]:
                bounds.append(date.fromisoformat(project["permitting_deadline"]))
            if not bounds:
                continue
            limits[key] = min(bounds)
            if durations[key] is None:
                continue
            starts[key] = span(working(limits[key], -1), durations[key], -1)
            prior = starts[key] - day
            for dep in predecessors[key]:
                limits[dep] = min(limits.get(dep, prior), prior)
        return limits, starts

    timing = {
        p.phase: dict(
            preference=p.model_dump(mode="json")["preference"],
            source="Agent",
            rationale=p.rationale,
            wait_evidence=p.wait_evidence,
        )
        for p in proposal.design_timing
    }
    for phase, preference in project.get("design_preferences", {}).items():
        timing[phase] = dict(
            preference=preference,
            source="Engineer",
            rationale="Reviewed project scheduling preference.",
        )
    preferred_finishes = deadlines | targets
    continuous = set()
    for phase, decision in timing.items():
        preference = decision["preference"]
        if preference == "continue":
            continuous.add(phase)
        elif preference != "target":
            desired = date.fromisoformat(preference)
            if phase in deadlines and desired > deadlines[phase]:
                if decision["source"] == "Agent":
                    raise ValueError(
                        f"The proposed {phase} finish {desired} exceeds its required deadline {deadlines[phase]}."
                    )
                desired = deadlines[phase]
                decision["rationale"] = (
                    "The required deadline takes precedence over the later requested finish."
                )
            preferred_finishes[phase] = desired
    limits, latest_starts = backward(deadlines)

    def forward(
        continuous_phases,
        target_starts,
        mobilization,
        has_design_target,
        delay=timedelta(0),
    ):
        completed, rows = {}, {}
        for key in order:
            t = tasks[key]
            deps = predecessors[key]
            begin = finish = driver = None
            start = available
            # Place design around its working targets. IFC follows actual design
            # and QC; construction alone is not an external IFC commitment.
            if (
                t.phase in continuous_phases
                or t.phase == "Scoping / Modeling"
                and "30%" in continuous_phases
            ):
                start = mobilization
            elif t.phase in ("Scoping / Modeling", "30%", "60%") and (
                has_design_target
            ):
                start = max(start, target_starts.get(key, start))
            if t.phase not in POST_RELEASE:
                start += delay
            elif t.phase == "Construction Support":
                start = max(start, date.fromisoformat(project["confirmed_start"]))
            else:
                completion = project.get("construction_finish")
                start = (
                    max(
                        start,
                        date.fromisoformat(project["confirmed_start"]),
                        date.fromisoformat(completion),
                    )
                    if completion
                    else None
                )
            if (
                start is not None
                and durations[key] is not None
                and all(completed[d] for d in deps)
            ):
                driver = max(deps, key=lambda d: completed[d]) if deps else None
                begin = working(
                    max(start, completed[driver] + day if driver else start)
                )
                if driver and working(completed[driver] + day) < begin:
                    driver = None
                finish = span(begin, durations[key], 1)
            rows[key] = dict(
                **t.model_dump(),
                start=begin.isoformat() if begin else None,
                finish=finish.isoformat() if finish else None,
                latest=limits[key].isoformat() if key in limits else None,
                latest_start=latest_starts[key].isoformat()
                if key in latest_starts
                else None,
                driver=driver,
            )
            completed[key] = finish
        return rows

    contracted = project["contracted_engineering"]
    months = context["rules"].get("contracting_lead_months")

    def place(continuous_phases, preferred_limits):
        _, target_starts = backward(preferred_limits)
        # Unless the project supplies an earlier start, continuing means
        # working forward from the first already-planned mobilization.
        first_design_start = min(
            (s for k, s in target_starts.items() if k in design_tasks),
            default=available,
        )
        mobilization = (
            available
            if project.get("available_from") or project.get("project_start")
            else max(available, first_design_start)
        )
        has_target = bool(
            {"30%", "60%"} & preferred_limits.keys() or project["target_ifc"]
        )
        args = continuous_phases, target_starts, mobilization, has_target
        baseline = forward(*args)
        if not contracted or months is None:
            return baseline, baseline, None
        first = min(
            (
                date.fromisoformat(r["start"])
                for r in baseline.values()
                if r["start"] and r["phase"] not in POST_RELEASE
            ),
            default=available,
        )
        month_index = first.month - 1 + int(months)
        year, month = first.year + month_index // 12, month_index % 12 + 1
        shifted = date(
            year, month, min(first.day, monthrange(year, month)[1])
        ) + timedelta(days=round((months % 1) * 30))
        return forward(*args, delay=shifted - first), baseline, (first, shifted)

    result, baseline, shift = place(continuous, preferred_finishes)
    if shift:
        first, shifted = shift
        assumptions.append(
            f"Contracting shifts the baseline engineering schedule once from {first} to {shifted} "
            f"({months:g} months; fractional months use 30 days). Requested dates stay fixed."
        )
    ifc = result[release]["finish"]
    variance = (
        (date.fromisoformat(ifc) - date.fromisoformat(project["target_ifc"])).days
        if ifc and project["target_ifc"]
        else None
    )
    if project["target_ifc"] and project["target_ifc"] > project["confirmed_start"]:
        findings.append(
            "External IFC falls after construction start. Confirm the release commitment."
        )
    if ifc and ifc > release_goal:
        findings.append(
            f"Forecast IFC {ifc} misses the release deadline {release_goal}."
        )
    reserve, misses = [], []
    for phase in ("30%", "60%"):
        rows = [r for r in result.values() if r["phase"] == phase]
        finish = (
            max(r["finish"] for r in rows) if all(r["finish"] for r in rows) else None
        )
        if finish and phase in deadlines:
            actual = date.fromisoformat(finish)
            if actual > deadlines[phase]:
                misses.append(
                    f"{phase} design finishes {finish}, after its latest date {deadlines[phase]}."
                )
            if actual > targets[phase]:
                reserve.append(dict(task=phase, days=(actual - targets[phase]).days))
    findings.extend(misses)
    orders = []
    order_misses = []
    for m in context["materials"]:
        target, placed = m["formal_order_by"], m.get("actual_order_date")
        planned = None
        gates = [result[key]["finish"] for key in order_gates[m["name"]]]
        ready = max(gates) if all(gates) else None
        if (
            not placed
            and not m["confirmed_delivery"]
            and m["procurement"] != "ordered"
            and target
            and ready
            and m.get("assumed_order_date")
        ):
            planned = max(ready, m["assumed_order_date"])
            if planned > target:
                findings.append(
                    f"{m['name']}: earliest formal order after procurement initiation and walkdown is {planned}, past {target}."
                )
        arrival = m["confirmed_delivery"] or (
            m["expected_delivery"] if placed else None
        )
        if planned:
            arrival = (
                date.fromisoformat(planned)
                + timedelta(days=m["calculation_inputs"]["elapsed_lead_days"])
            ).isoformat()
        margin = (
            (date.fromisoformat(m["need_by"]) - date.fromisoformat(arrival)).days
            if arrival
            else None
        )
        if margin is not None and margin < 0:
            order_misses.append(
                f"{m['name']} would arrive {arrival}, {-margin} days after its site deadline {m['need_by']}."
            )
        fixed = m["calculation_inputs"]["explicit_need_by"]
        supports = None
        if arrival and (not fixed or arrival <= fixed):
            supports = (
                date.fromisoformat(arrival)
                + timedelta(days=m["calculation_inputs"]["readiness_days"])
            ).isoformat()
        orders.append(
            dict(
                material=m["name"],
                engineering_ready=ready,
                gate_tasks=order_gates[m["name"]],
                planned_order=planned,
                formal_deadline=target,
                projected_delivery=arrival,
                delivery_margin_days=margin,
                earliest_construction=supports,
                initiation_deadline=m["initiate_by"],
                actual_order=placed,
            )
        )
    driver, chain = release, []
    while driver and ifc:
        chain.append(driver)
        driver = result[driver]["driver"]
    if project["permitting_deadline"]:
        assumptions.append(
            f"Permit submission is due {project['permitting_deadline']}. Agency approval timing is separate."
        )
    staffing = "Confirm internal capacity before deciding whether contracted engineering is needed."
    engineering_effort = sum(
        t.hours or 0 for t in tasks.values() if t.role == "engineering"
    )
    hour_budget = project.get("available_engineering_hours")
    shortfall = (
        max(0, engineering_effort - hour_budget) if hour_budget is not None else None
    )
    if contracted:
        staffing = "Contracted engineering selected by the engineer."
    elif confirmed["engineering"] == 0:
        staffing = "No internal engineers are available. Arrange internal capacity or consider contracted support."
    elif shortfall:
        staffing = (
            f"Assigned engineering work exceeds the internal project budget by {shortfall:g} hours. "
            "Contracted support is recommended unless additional internal hours are confirmed."
        )
        findings.append(staffing)
    elif all(confirmed.values()) and ifc:
        staffing = (
            "Current capacity misses a design or release deadline. Add internal capacity, consider contracting, or revise the date."
            if misses or ifc > release_goal
            else "Confirmed internal capacity meets the design and release deadlines."
        )
    action = next(iter(order_misses or misses), None)
    if not action and ifc and ifc > release_goal:
        action = f"Forecast IFC {ifc} misses the release deadline {release_goal}."
    if not action and (shortfall or 0 in confirmed.values()):
        action = (
            staffing
            if confirmed["engineering"] == 0 or shortfall
            else "An independent reviewer is needed before IFC can be dated."
        )
    phase_results = {}
    for phase, label in PHASE_LABELS.items():
        rows = [r for r in result.values() if r["phase"] == phase]
        known = [r["hours"] for r in rows if r["hours"] is not None]
        phase_results[phase] = dict(
            label=label,
            hours=round(sum(known), 6) if rows and len(known) == len(rows) else None,
            allocated_hours=round(sum(known), 6),
            task_count=len(rows),
            finish=max(r["finish"] for r in rows)
            if rows and all(r["finish"] for r in rows)
            else None,
        )
    for phase in ("30%", "60%"):
        option = result
        if phase not in continuous:
            comparison_limits = dict(preferred_finishes)
            if phase in targets:
                comparison_limits[phase] = targets[phase]
            else:
                comparison_limits.pop(phase, None)
            option, _, _ = place(continuous | {phase}, comparison_limits)
        finishes = [r["finish"] for r in option.values() if r["phase"] == phase]
        phase_results[phase].update(
            latest=deadlines[phase].isoformat() if phase in deadlines else None,
            internal_target=targets[phase].isoformat() if phase in targets else None,
            timing=timing.get(
                phase,
                dict(
                    preference="target",
                    source="Baseline",
                    rationale="Plan against the internal design target.",
                ),
            ),
            continuous_finish=max(finishes) if finishes and all(finishes) else None,
        )
    for row in result.values():
        if (
            row["activity"] == "permit package"
            and row["finish"]
            and project["permitting_deadline"]
            and row["finish"] > project["permitting_deadline"]
        ):
            issue = f"Permit package finishes {row['finish']}, after submission is due {project['permitting_deadline']}."
            findings.append(issue)
            action = action or issue
    checked = dict(
        tasks=list(result.values()),
        phases=phase_results,
        procurement=orders,
        unallocated=max(0, round(total - assigned, 6)),
        reserve_used=reserve,
        review_action=action,
        material_construction_bound=max(x["earliest_construction"] for x in orders)
        if orders
        and project["material_scope_confirmed"]
        and all(x["earliest_construction"] for x in orders)
        else None,
        forecast_ifc=ifc,
        internal_baseline_ifc=baseline[release]["finish"],
        ifc_variance_days=variance,
        staffing=staffing,
        engineering_shortfall_hours=shortfall,
        capacity=caps,
        assumptions=assumptions,
        critical_path=[result[k]["name"] for k in reversed(chain)],
        critical_path_ids=list(reversed(chain)),
        findings=list(dict.fromkeys(findings)),
        method="Work backward from design targets and outstanding order gates, then apply availability, sequencing and independent final QC. Construction support and closeout follow release.",
    )
    checked["material_assessment"] = material_assessment(context, orders)
    checked["material_verdict"] = checked["material_assessment"]["summary"]
    checked["risk_register"] = risk_register(context, checked)
    return checked


def choose_design_timing(context, proposal, baseline, hosted, project_record):
    phases = ("30%", "60%")
    continuous = proposal.model_copy(
        update={
            "design_timing": [
                DesignTiming(
                    phase=phase,
                    preference="continue",
                    rationale="Comparison with the same work and staff.",
                )
                for phase in phases
            ]
        }
    )

    def comparison(result):
        return dict(
            designs={
                phase: {
                    k: result["phases"][phase][k]
                    for k in (
                        "finish",
                        "internal_target",
                        "latest",
                        "continuous_finish",
                    )
                }
                for phase in phases
            },
            walkdown_finish=next(
                t["finish"] for t in result["tasks"] if t["id"] == proposal.walkdown_id
            ),
            forecast_ifc=result["forecast_ifc"],
            orders=result["procurement"],
            material_readiness=result["material_assessment"]["materials"],
        )

    evidence = [text for _, text in design_staging(context)]
    request = dict(
        project_scope=project_record.get("scope"),
        staging_evidence=evidence,
        engineer_preferences=context["project"].get("design_preferences", {}),
        staff=baseline["capacity"],
        target_schedule=comparison(baseline),
        continuous_schedule=comparison(schedule(context, continuous)),
    )
    messages = [
        dict(role="system", content=TIMING),
        dict(role="user", content=json.dumps(request)),
    ]
    errors = []
    for _ in range(2):
        try:
            decision = hosted.structured(messages, TimingChoices, 1250)
            if {d.phase for d in decision.phases} != set(phases):
                raise ValueError("Choose timing once each for 30% and 60% design.")
            selected = proposal.model_copy(update={"design_timing": decision.phases})
            checked = schedule(context, selected)
            for choice in decision.phases:
                dates = checked["phases"][choice.phase]
                if (
                    dates["timing"]["source"] == "Agent"
                    and dates["finish"]
                    and dates["continuous_finish"]
                    and dates["finish"] > dates["continuous_finish"]
                ):
                    quote = " ".join((choice.wait_evidence or "").casefold().split())
                    if not quote or not any(
                        quote in " ".join(item.casefold().split()) for item in evidence
                    ):
                        raise ValueError(
                            f"{choice.phase} can finish {dates['continuous_finish']} without waiting. Cite the project reason to defer it or choose continue."
                        )
            return selected, checked, request, errors
        except (ValueError, KeyError, OSError, IndexError) as exc:
            errors.append(str(exc)[:500])
            if isinstance(exc, OSError) or "HTTP" in str(exc) or "credits" in str(exc):
                break
            messages.append(dict(role="user", content=errors[-1]))
    baseline["assumptions"].append(
        "The agent timing review was unavailable. The schedule uses the baseline timing and any engineer preferences."
    )
    return proposal, baseline, request, errors


def make_plan(context, hosted=None, view=None):
    attempts = []
    valid = None
    configured = bool(os.getenv("PGE_LOCAL_MODEL_URL") and os.getenv("PGE_LOCAL_MODEL"))
    if prior := context.get("retained_plan"):
        # A timing or staffing edit tests the same work. Old proposals can contain
        # retired model-authored risk fields, which never enter the new register.
        proposal = Proposal.model_validate(
            {k: v for k, v in prior["proposal"].items() if k in Proposal.model_fields}
        )
        valid = dict(
            mode=prior["mode"],
            retained_from_revision=prior["revision"],
            proposal=proposal.model_dump(mode="json"),
            schedule=schedule(context, proposal),
            attempts=attempts,
            prompts={},
        )
    elif hosted or configured:
        for _ in range(3):
            proposal = None
            try:
                if hosted:
                    record = hosted.forecast_record(view)
                    record.update(
                        previous_tasks=context.get("previous_tasks", []),
                        conductor_work_in_scope=context["conductor"]["applicable"]
                        is True,
                        requires_standards_review=context["guardrails"][
                            "standards_review_before_final_qc"
                        ],
                        historical_coverage=context["history"]["status"],
                    )
                    if attempts:
                        record["validation_feedback"] = attempts[-1]
                    allocation = hosted.structured(
                        [
                            dict(role="system", content=HOSTED_PLAN),
                            dict(role="user", content=json.dumps(record)),
                        ],
                        AllocationProposal,
                        5500,
                    )
                    proposal = allocation.allocate(context)
                else:
                    proposal = model_proposal(context, attempts)
                result = schedule(context, proposal)
                if hosted:
                    proposal, result, timing_input, timing_feedback = (
                        choose_design_timing(
                            context, proposal, result, hosted, record["project"]
                        )
                    )
                valid = dict(
                    mode=f"OpenAI · {hosted.model}" if hosted else "Local model",
                    prompts={"planner": HOSTED_PLAN if hosted else LOCAL_PLAN},
                    proposal=proposal.model_dump(mode="json"),
                    schedule=result,
                    attempts=attempts,
                )
                if hosted:
                    valid["planner_input"] = record
                    valid["allocation_proposal"] = allocation.model_dump(mode="json")
                    valid["prompts"]["design_timing"] = TIMING
                    valid["timing_input"] = timing_input
                    valid["timing_feedback"] = timing_feedback
                repair = [
                    s
                    for s in result["findings"]
                    if "misses the release deadline" in s
                    or "after its latest date" in s
                    or "earliest formal order" in s
                ]
                if repair and len(attempts) < 2:
                    attempts.append(
                        dict(proposal=proposal.model_dump(mode="json"), findings=repair)
                    )
                    continue
                break
            except (ValueError, OSError, KeyError, IndexError) as exc:
                issue = dict(error=str(exc)[:500])
                if proposal is not None:
                    issue["proposal"] = proposal.model_dump(mode="json")
                attempts.append(issue)
                if "credits" in str(exc) or "HTTP" in str(exc) or "API key" in str(exc):
                    break
    if valid:
        if hosted:
            record = valid.get("planner_input") or hosted.forecast_record(view)
            scheduled = valid["schedule"]
            summary_input = dict(
                project=record["project"],
                requested_construction=context["project"]["confirmed_start"],
                external_ifc_commitment=context["project"]["target_ifc"],
                design_targets_and_latest=context["guardrails"]["milestones"],
                hours=context["hours"]["total"],
                materials=record["materials"],
                material_verdict=scheduled["material_verdict"],
                material_assessment=scheduled["material_assessment"],
                risk_register=scheduled["risk_register"],
                conductor=context.get("conductor_finding")
                if context["conductor"]["applicable"] is True
                else None,
                schedule={
                    k: scheduled[k]
                    for k in (
                        "phases",
                        "forecast_ifc",
                        "procurement",
                        "critical_path",
                        "staffing",
                        "capacity",
                        "assumptions",
                        "findings",
                        "review_action",
                        "unallocated",
                    )
                },
            )
            valid["narrative_input"] = summary_input
            valid["prompts"]["report_writer"] = SUMMARY
            try:
                narrative = hosted.structured(
                    [
                        dict(
                            role="system",
                            content=SUMMARY,
                        ),
                        dict(role="user", content=json.dumps(summary_input)),
                    ],
                    ForecastSummary,
                    700,
                )
                bullets = narrative.model_dump()
                supplied = json.dumps(summary_input)
                for line in bullets.values():
                    if any(
                        d not in supplied
                        for d in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", line)
                    ):
                        raise ValueError(
                            "Summary cited a date outside the validated forecast."
                        )
                    if any(
                        float(h.replace(",", "")) != context["hours"]["total"]
                        for h in re.findall(
                            r"(?<![\w.])([\d,]+(?:\.\d+)?)\s+(?:engineering\s+)?hours?\b",
                            line,
                            re.I,
                        )
                    ):
                        raise ValueError(
                            "Summary quoted hours other than the calculated project total."
                        )
                valid["summary"] = bullets
            except (ValueError, OSError, IndexError, KeyError) as exc:
                attempts.append(
                    dict(error=f"Report narrative unavailable: {str(exc)[:300]}")
                )
        return valid
    proposal = offline(context)
    return dict(
        mode="Offline planning scenario",
        proposal=proposal.model_dump(mode="json"),
        schedule=schedule(context, proposal),
        attempts=attempts,
    )
