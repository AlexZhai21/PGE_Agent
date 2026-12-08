"""Derive feasibility and reportable risks from AA evidence and the current calculations."""

from datetime import date


def days_between(later, earlier):
    return (date.fromisoformat(later) - date.fromisoformat(earlier)).days


def material_assessment(context, orders=None):
    scheduled = {r["material"]: r for r in orders or []}
    rows = []
    for m in context["materials"]:
        order = scheduled.get(m["name"])
        arrival = (
            order["projected_delivery"]
            if order is not None
            else m["confirmed_delivery"] or m["expected_delivery"]
        )
        margin = days_between(m["need_by"], arrival) if arrival else None
        status = m["status"]
        if status == "blocked":
            result = "infeasible"
        elif status == "clarify" or margin is not None and margin < 0:
            result = "conditional_miss"
        elif not arrival or status == "unknown":
            result = "unknown"
        else:
            result = "verified" if m["confirmed_delivery"] else "conditional"
        if (
            result in ("infeasible", "conditional_miss")
            and margin is not None
            and margin < 0
        ):
            prefix = (
                "Verified site delivery"
                if m["confirmed_delivery"]
                else "Projected site delivery"
            )
            description = f"{m['name']}: {prefix} {arrival} misses the {m['need_by']} site requirement by {-margin} calendar days."
        elif (
            result == "unknown"
            and (hist := m.get("historical_scenario"))
            and hist["days_late"] > 0
        ):
            description = f"{m['name']} would arrive {hist['days_late']} days late using the historical {hist['weeks']:g}-week estimate. Current feasibility is undetermined."
        elif (
            result == "unknown"
            and order is not None
            and m["lead_weeks"] is not None
            and not arrival
        ):
            description = f"{m['name']}: the {m['lead_weeks']:g}-week lead is available. The order or delivery cannot yet be dated under this plan."
        else:
            description = f"{m['name']}: {m['reason']}"
        rows.append(
            dict(
                material=m["name"],
                status=result,
                need_by=m["need_by"],
                arrival=arrival,
                margin_days=margin,
                detail=description,
            )
        )
    concerns = []
    controlling = None
    for outcome, message in (
        (
            "infeasible",
            "The requested construction date is infeasible under the reviewed procurement inputs.",
        ),
        (
            "conditional_miss",
            "The current procurement plan cannot support the requested construction date under its assumptions.",
        ),
        ("unknown", "Overall material feasibility is undetermined."),
    ):
        affected = [r["detail"] for r in rows if r["status"] == outcome]
        if affected:
            if outcome == "unknown" and controlling:
                message = "Additional materials still need verification."
            controlling = controlling or outcome
            concerns.extend([message, *affected])
    if controlling:
        return dict(status=controlling, summary=" ".join(concerns), materials=rows)
    if not context["project"]["material_scope_confirmed"]:
        status, summary = (
            "unknown",
            "Overall material feasibility is undetermined until the required material scope is confirmed.",
        )
    elif not rows:
        status, summary = (
            "not_required",
            "The engineer confirmed that no long-lead material is required.",
        )
    elif any(r["status"] == "conditional" for r in rows):
        status, summary = (
            "conditional",
            "The material dates fit under the stated procurement assumptions.",
        )
    else:
        status, summary = (
            "verified",
            "All reviewed materials have verified on-time site delivery dates.",
        )
    return dict(status=status, summary=summary, materials=rows)


def risk_register(context, schedule=None):
    """Every row is a cited AA risk or the result of a named engineering check."""
    p = context["project"]
    out = []

    def calculated(rule, subject, priority, day, impact, action, **inputs):
        out.append(
            dict(
                source="Calculation",
                rule=rule,
                driver=subject,
                priority=priority,
                date=day,
                impact=impact,
                action=action,
                inputs=inputs,
            )
        )

    assessment = (
        schedule["material_assessment"] if schedule else material_assessment(context)
    )
    materials = {m["name"]: m for m in context["materials"]}
    for row in assessment["materials"]:
        m = materials[row["material"]]
        status, margin = row["status"], row["margin_days"]
        if status in {"infeasible", "conditional_miss", "unknown"} or margin == 0:
            impact = (
                row["detail"]
                if status in {"infeasible", "conditional_miss", "unknown"}
                else (
                    f"Delivery {row['arrival']} coincides with the site deadline. Delivery margin is 0 calendar days."
                )
            )
            fixed_need = m["calculation_inputs"]["explicit_need_by"]
            action = (
                "Resolve the fixed site requirement or obtain an earlier delivery."
                if fixed_need and row["arrival"] and row["arrival"] > fixed_need
                else "Verify the supplier commitment or revise the construction date."
                if status in {"infeasible", "conditional_miss"}
                else "Confirm the applicable lead, procurement status or dated site commitment."
                if status == "unknown"
                else "Track the order and verify the on-site delivery commitment."
            )
            calculated(
                "Material site readiness",
                row["material"],
                0
                if status == "infeasible"
                else 1
                if status == "conditional_miss"
                else 2,
                m["need_by"],
                impact,
                action,
                need_by=m["need_by"],
                delivery=row["arrival"],
                margin_days=margin,
                lead_weeks=m["lead_weeks"],
                lead_source=m["lead_source"],
                status=status,
            )
    if not p["material_scope_confirmed"]:
        calculated(
            "Procurement coverage",
            "Material scope",
            2,
            None,
            "Overall readiness depends on confirming the list of required materials.",
            "Review the project material list.",
            scope_confirmed=False,
        )
    if schedule:
        for phase in ("30%", "60%"):
            band = schedule["phases"][phase]
            actual, target, latest = (
                band["finish"],
                band["internal_target"],
                band["latest"],
            )
            if actual and target and actual > target:
                consumed = days_between(actual, target)
                late = days_between(actual, latest)
                impact = (
                    f"Forecast {actual} misses the required deadline by {late} calendar days."
                    if late > 0
                    else f"Forecast {actual} uses {consumed} days of the internal reserve. {max(0, -late)} days remain to the deadline."
                )
                calculated(
                    "Design deadline and reserve",
                    band["label"],
                    1 if late > 0 else 2,
                    latest,
                    impact,
                    "Review sequencing or available staff.",
                    forecast=actual,
                    target=target,
                    latest=latest,
                    reserve_used_days=consumed,
                )
        release = schedule["forecast_ifc"]
        limit = min(d for d in (p["target_ifc"], p["confirmed_start"]) if d)
        if release and release > limit:
            calculated(
                "Release deadline",
                "IFC release",
                1,
                limit,
                f"Forecast release {release} is {days_between(release, limit)} calendar days late.",
                "Review capacity, independent QC and the release commitment.",
                forecast=release,
                deadline=limit,
            )
        for row in schedule["tasks"]:
            due = p["permitting_deadline"]
            if (
                row["activity"] == "permit package"
                and due
                and row["finish"]
                and row["finish"] > due
            ):
                calculated(
                    "Permit submission",
                    row["name"],
                    1,
                    due,
                    f"The package finishes {days_between(row['finish'], due)} calendar days after submission is due.",
                    "Advance the package work or verify the agency date.",
                    finish=row["finish"],
                    deadline=due,
                )
        for role, key in (
            ("engineering", "engineers"),
            ("independent QC", "reviewers"),
        ):
            if p[key] == 0:
                calculated(
                    "Role capacity",
                    role,
                    1,
                    None,
                    f"The project has zero available {role} staff.",
                    "Review the staffing assignment.",
                    available=0,
                )
        if (shortfall := schedule["engineering_shortfall_hours"]) and shortfall > 0:
            calculated(
                "Internal capacity budget",
                "Engineering hours",
                1,
                None,
                f"The engineering allocation exceeds the confirmed budget by {shortfall:g} hours.",
                "Confirm more internal capacity or assess contracting.",
                budget=p["available_engineering_hours"],
                shortfall_hours=shortfall,
            )
        if path := schedule["critical_path"]:
            calculated(
                "Engineering release path",
                "IFC release sequence",
                4,
                release,
                "Final controlling work: " + " then ".join(path) + ".",
                "Protect this sequence and its independent reviewer.",
                task_ids=schedule["critical_path_ids"],
            )
    evidence = {
        e["evidence_id"]: e
        for e in context["evidence"]
        if e.get("field") in {"aa_risks", "aa_critical_paths"}
        and e.get("origin") == "document"
        and e.get("page")
    }
    seen = set()
    for risk in sorted(
        p["aa_risks"],
        key=lambda r: bool(r["likelihood"]) + bool(r["mitigation"]),
        reverse=True,
    ):
        ev = evidence.get(risk["evidence_id"])
        description = " ".join(risk["description"].casefold().split())
        if (
            not ev
            or not description
            or description not in " ".join(ev["original_text"].casefold().split())
            or (ev["field"], ev["page"], description) in seen
        ):
            continue
        seen.add((ev["field"], ev["page"], description))
        path = ev["field"] == "aa_critical_paths"
        out.append(
            dict(
                source="AA",
                kind="critical_path" if path else "risk",
                driver=risk["description"],
                date=None,
                priority=3,
                impact="The AA identifies this as a controlling schedule driver."
                if path
                else "Documented project risk"
                + (
                    f". AA likelihood: {risk['likelihood']}."
                    if risk["likelihood"]
                    else "."
                ),
                action=risk["mitigation"]
                or (
                    "Track the documented dependency."
                    if path
                    else "Confirm the mitigation with the project engineer."
                ),
                evidence_id=ev["evidence_id"],
                page=ev["page"],
                quote=ev["original_text"],
            )
        )
    return sorted(out, key=lambda r: (r["priority"], r["date"] or "9999", r["driver"]))
