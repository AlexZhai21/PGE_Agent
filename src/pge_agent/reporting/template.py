"""Populate the fixed rows of the PG&E v2 report from a single forecast revision."""

from ..planning.forecast import PHASE_LABELS, POST_RELEASE


def value(v, missing="Not supplied"):
    if v is None or v == "":
        return missing
    if isinstance(v, bool):
        return "Yes" if v else "No"
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".")
    return str(v)


def milestone_rows(context, plan):
    p, sched = context["project"], plan["schedule"]
    tasks = sched["tasks"]
    phases = sched["phases"]
    guards = {m["phase"].split()[0]: m for m in context["guardrails"]["milestones"]}

    def activity(label, rows, basis):
        finish = (
            max(r["finish"] for r in rows)
            if rows and all(r["finish"] for r in rows)
            else None
        )
        return (label, finish, "Forecast" if finish else "Undated", basis)

    def design(phase):
        guard = guards.get(phase, {})
        latest, target, finish = (
            guard.get("latest"),
            guard.get("target"),
            phases[phase]["finish"],
        )
        status = (
            "Deadline unconfirmed"
            if not latest
            else "Forecast pending"
            if not finish
            else (
                "Forecast late"
                if finish > latest
                else "Using reserve"
                if finish > target
                else "Within target"
            )
        )
        note = f"Forecast finish {value(finish, 'pending')}. Internal target {value(target, 'unconfirmed')}."
        timing = phases[phase].get("timing", {})
        if timing.get("source") in ("Agent", "Engineer"):
            choice = {
                "continue": "continue after prerequisites",
                "target": "use the internal target",
            }.get(timing["preference"], timing["preference"])
            note += f" {timing['source']} preference: {choice}. {timing['rationale']}"
        return (
            PHASE_LABELS[phase] + " Complete",
            latest,
            status,
            note,
        )

    permit = p["permitting_deadline"]
    permit_tasks = [r for r in tasks if r.get("activity") == "permit package"]
    material_tasks = [r for r in tasks if r.get("activity") == "material requirements"]
    open_materials = [
        m
        for m in context["materials"]
        if not m["confirmed_delivery"] and m["procurement"] != "ordered"
    ]
    dates = [m["formal_order_by"] for m in open_materials if m["formal_order_by"]]
    first = min(dates, default=None)
    controlling = [
        m["name"] for m in open_materials if first and m["formal_order_by"] == first
    ]
    order_note = (
        ", ".join(controlling)
        + ". Complete walkdown and close comments before formal ordering."
        if controlling
        else (
            "Check individual material status and evidence in section 5."
            if context["materials"]
            else context["material_verdict"]
        )
    )
    if any(not m["formal_order_by"] for m in open_materials) and first:
        order_note += " Other order deadlines are unverified."
    no_permit = str(p.get("permitting") or "").strip().lower() in {
        "none",
        "not required",
        "no permits required",
    }
    ifc = sched["forecast_ifc"]
    external = p["target_ifc"]
    return [
        activity(
            "Kickoff / Scoping Complete",
            [r for r in tasks if r["phase"] == "Scoping / Modeling"],
            "Forecast from allocated scoping work."
            if phases["Scoping / Modeling"]["task_count"]
            else "No separate scoping finish in the allocation.",
        ),
        activity(
            "Field Walkdown Complete",
            [r for r in tasks if r["id"] == plan["proposal"]["walkdown_id"]],
            "Includes field walkdown and closure of ordering comments.",
        ),
        design("30%"),
        activity(
            "Permit Package Ready",
            permit_tasks,
            "Forecast package preparation."
            if permit_tasks
            else "No separate package date established.",
        )
        if not no_permit
        else (
            "Permit Package Ready",
            None,
            "Not applicable",
            "Project records indicate no permit is required.",
        ),
        (
            "Permit Submit-By",
            permit,
            "Project deadline"
            if permit
            else "Not applicable"
            if no_permit
            else "Unconfirmed",
            "Project-specific submission deadline."
            if permit
            else "No required submission."
            if no_permit
            else "Obtain the applicable agency deadline if permitting is required.",
        ),
        design("60%"),
        activity(
            "Material Requirements Finalized",
            material_tasks,
            "Completion of identified material requirements work."
            if material_tasks
            else "No separate finalization milestone is evidenced.",
        ),
        (
            "Critical Material Order Action",
            first,
            "Order deadline"
            if first
            else "Verify scope or commitment"
            if open_materials or not p["material_scope_confirmed"]
            else "No open order",
            order_note,
        ),
        (
            "Internal IFC Complete",
            ifc,
            "Forecast" if ifc else "Undated",
            "Projected engineering release after 60% design and independent final QC."
            if ifc
            else "A release requires dated design work and independent QC capacity.",
        ),
        (
            "External Target IFC",
            external,
            "Supplied target" if external else "Not supplied",
            "External project requirement."
            if external
            else "No external commitment is on record. The forecast release appears above.",
        ),
    ]


def material_rows(context, plan):
    orders = {o["material"]: o for o in plan["schedule"]["procurement"]}
    rows = []
    for m in context["materials"]:
        scenario = m.get("historical_scenario") or {}
        lead, formal, buffered = m["lead_weeks"], m["formal_order_by"], m["initiate_by"]
        order = orders[m["name"]]
        action = "Walkdown and close comments"
        if m["confirmed_delivery"]:
            action = "Track verified site delivery"
        elif m["procurement"] == "ordered":
            action = "Track existing order"
        else:
            if len(order["gate_tasks"]) > 1:
                action += " and finalize ordering specifications"
            if order["engineering_ready"]:
                action += f" by {order['engineering_ready']} (forecast)"
        notes = [m["reason"]]
        status = {
            "conditional": "Conditional",
            "confirmed": "Verified delivery",
            "blocked": "Infeasible",
            "clarify": "Resolve conflict",
        }.get(m["status"], "Unverified")
        if scenario:
            label = " (scenario)"
            lead = value(scenario["weeks"]) + label
            formal = scenario["formal_order_by"] + label
            buffered = scenario["initiate_by"] + label
            status = "Historical only"
            notes.append(scenario["source"] + ".")
            if scenario["days_late"] > 0:
                notes.append(
                    f"Scenario misses the site deadline by {scenario['days_late']} days."
                )
        elif m["lead_source"]:
            notes.append(f"{m['lead_source']}, {m['lead_as_of']}.")
        if m.get("lead_range_weeks"):
            low, high = m["lead_range_weeks"]
            lead = f"{low:g}–{high:g} (dates use {high:g})"
        if order.get("actual_order") or order.get("planned_order"):
            notes.append(
                (
                    "Ordered " + order["actual_order"]
                    if order["actual_order"]
                    else "Planned formal order " + order["planned_order"]
                )
                + "."
            )
        if arrival := m["confirmed_delivery"] or order.get("projected_delivery"):
            notes.append(
                f"{'Confirmed' if m['confirmed_delivery'] else 'Projected'} on site {arrival}."
            )
        if (
            order.get("delivery_margin_days") is not None
            and order["delivery_margin_days"] < 0
        ):
            status = "Projected late"
            notes.append(f"Misses site need by {-order['delivery_margin_days']} days.")
        rows.append(
            (
                m["name"],
                m["need_by"],
                lead,
                formal,
                buffered,
                action,
                status,
                " ".join(notes),
            )
        )
    return rows


def hours_rows(context, plan):
    schedule, hours = plan["schedule"], context["hours"]
    reviewed = context["project"].get("workload_range") or {}
    rows = []
    for phase, label in PHASE_LABELS.items():
        group = schedule["phases"][phase]
        effort = group["hours"]
        if effort is not None:
            cell = value(effort)
        elif group["allocated_hours"]:
            cell = f"{value(group['allocated_hours'])} allocated; remaining effort open"
        elif group["task_count"]:
            cell = "Effort pending"
        elif phase in POST_RELEASE:
            cell = "No separate effort established in the forecast scope"
        else:
            cell = "No separate allocation established"
        rows.append((label, cell))
    rows.extend(
        [
            ("Expected Total", value(hours["total"])),
            (
                "Low / High Range",
                f"{value(reviewed['low'])} / {value(reviewed['high'])} h. {reviewed['basis']}"
                if reviewed.get("low") is not None
                else "Not established for this project's total engineering scope",
            ),
            (
                "Confidence",
                f"{reviewed['confidence']}. {reviewed['basis']}"
                if reviewed.get("confidence")
                else "No calibrated project confidence rating available",
            ),
        ]
    )
    return rows


def risk_rows(context, plan):
    rows = []
    for n, risk in enumerate(plan["schedule"]["risk_register"], 1):
        source = (
            f"AA page {risk['page']}"
            if risk["source"] == "AA"
            else f"Calculated: {risk['rule']}"
        )
        rows.append(
            (
                n,
                risk["driver"] + "\n" + source,
                risk["date"],
                risk["impact"],
                risk["action"],
            )
        )
    return rows
