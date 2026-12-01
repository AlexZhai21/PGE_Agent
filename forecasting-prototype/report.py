"""Render the forecast record as a project engineer's Markdown review copy."""
from datetime import date
from html import escape
import re


EMPTY = "—"
MILESTONES = {
    "kickoff": "Project kickoff", "engineering_start": "Engineering start / 0% design",
    "scoping_complete": "Scoping complete", "design30": "Walkdown / 30% design",
    "design60": "60% design (definition pending)", "ifc": "Internal IFC",
    "external_ifc": "External IFC", "construction_start": "Construction start",
    "in_service": "In service",
}
TASKS = {
    "existing_poles": ("Existing-pole modeling and checking", "poles"),
    "replacement_poles": ("Replacement design and checking", "poles"),
    "estimate_qc_poles": ("Estimate quality check", "poles"),
    "sketches_to_draft": ("Sketch drafting", "sketches"),
    "sheets_to_check": ("Sketch sheet checking", "sheets"),
}
STATUS = {
    "infeasible_as_entered": "Infeasible as entered",
    "unverified": "Feasibility awaits confirmation",
    "at_risk": "At risk",
    "feasible_under_entered_assumptions": "Feasible under the entered assumptions",
}


def name(value):
    if value is None:
        return EMPTY
    labels = {"frp": "FRP poles", "acsr": "ACSR conductor", "tsp": "Tubular steel poles",
              "ifc": "Internal IFC", "design_30": "30% design", "release_ifc": "IFC release",
              "construction_support": "Construction support", "closeout": "Closeout",
              "task_based": "Counted tasks", "interface": "Structure and interface rates"}
    if isinstance(value, str) and value.startswith("delivery:"):
        item = value.split(":", 1)[1]
        return f"Delivery of {labels.get(item, item)}"
    return labels.get(value) or MILESTONES.get(value, str(value).replace("_", " ").replace(":", " · "))


def fmt(value):
    if value is None or value == "" or value == [] or value == {}:
        return EMPTY
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return ", ".join(f"{name(k)} = {fmt(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return ", ".join(fmt(v) for v in value)
    if isinstance(value, float):
        return f"{value:g}"
    return escape(str(value), quote=False).replace("&amp;", "&").replace("|", r"\|").replace("\n", " ")


def table(doc, heads, rows):
    doc.extend(["", "| " + " | ".join(heads) + " |",
                "| " + " | ".join(["---"] * len(heads)) + " |"])
    doc.extend("| " + " | ".join(fmt(v) for v in row) + " |" for row in rows)
    doc.append("")


def plain_label(value):
    return str(value).replace("_", " ").replace(";", ",").strip().rstrip(".")


def heading(doc, title, level=2):
    doc.extend(["", "#" * level + " " + title, ""])


def gap(value):
    if value is None:
        return EMPTY
    if value == 0:
        return "On date"
    return f"{abs(value)} {'day' if abs(value) == 1 else 'days'} {'late' if value > 0 else 'early'}"


def allowance_range(row):
    return f"{fmt(row.get('low'))}–{fmt(row.get('high'))} h" if row else None


def date_span(start, finish):
    if not start or not finish:
        return None
    # Elapsed days between endpoints. Task calendars can also contain nonworking days.
    return (date.fromisoformat(str(finish)) - date.fromisoformat(str(start))).days


def executive(doc, r, p):
    info, rv = r.get("project_info", {}), r.get("review", {})
    policy = r.get("policy", {})
    doc.extend([f"# {fmt(r.get('project'))}", "", "Transmission line project forecast • Internal planning copy"])
    table(doc, ["Project ID", "Requested by", "Forecast as of", "Run ID", "Project engineer review"],
          [(info.get("id", info.get("project_id")), info.get("requestor", info.get("requested_by")),
            r.get("as_of"), r.get("run_id"), rv.get("status", "Awaiting engineer review"))])
    if r.get("generated_at"):
        doc.append(f"Generated {fmt(r['generated_at'])}.")
    heading(doc, "1. Executive summary")
    status = STATUS.get(r.get("status"), name(r.get("status", "pending")))
    doc.append(f"**{status}.** External Issued for Construction (IFC) target **{fmt(r.get('external_ifc'))}**. "
               f"Internal IFC deadline **{fmt(r.get('buffered_ifc'))}**.")
    blockers = [x for x in r.get("risks", []) if x.get("level") == "blocking"]
    if r.get("external_ifc_forecast"):
        doc.append(f"Projected external IFC **{fmt(r['external_ifc_forecast'])}** "
                   f"({gap(r.get('external_ifc_days_after_target'))} against the PM target).")
    windows = r.get("window_conflicts", {})
    if windows:
        for key, win in windows.items():
            constraints = [name(c) for c in win.get("constraints", []) if not c.startswith("entered work window ends ")]
            doc.extend(["", f"**{name(key).capitalize()} window.** The earliest possible start is **{fmt(win.get('earliest_start'))}**. "
                        f"Driving constraint — {fmt(constraints or ['entered capacity and prerequisites'])}. "
                        f"Expected finish with the same capacity is **{fmt(win.get('earliest_finish_without_window'))}**, "
                        f"**{gap(win.get('gap_days'))}** against the **{fmt(win.get('window_end'))}** window."])
    release_conflicts = []
    for key, item in r.get("materials", {}).items():
        release = item.get("release_ready")
        deadline = item.get("buffered_order_by")
        if release and deadline and str(release) > str(deadline) and not item.get("actual_order") and not item.get("received"):
            release_conflicts.append(f"{key.upper()} (release {release}, {gap(item.get('release_days_after_action'))} against {deadline})")
    if release_conflicts:
        doc.extend(["", "**Procurement needs a decision.** Design release comes after the buffered ordering deadline for "
                    + ", ".join(release_conflicts) + ". Confirm an early release or revise the procurement plan."])
    if blockers:
        problem = blockers[0]
        doc.extend(["", f"**Immediate issue.** {fmt(name(problem.get('target')))} — {fmt(problem.get('message'))} "
                    f"{fmt(problem.get('action'))}",
                    "", f"{len(blockers)} blocking {'issue is' if len(blockers) == 1 else 'issues are'} recorded. See Risks and roadblocks for owners and acknowledgment."])
    elif r.get("risks"):
        first = r["risks"][0]
        doc.extend(["", f"**First item for review.** {fmt(first.get('message'))} {fmt(first.get('action'))}"])
    if policy:
        doc.extend(["", f"Applied schedule policy **{fmt(policy.get('label'))}** ({fmt(policy.get('status'))}). "
                    f"IFC allowance **{fmt(policy.get('ifc_buffer_days'))} calendar days**. "
                    f"Procurement allowance **{fmt(policy.get('procurement_buffer_days'))} calendar days**."
                    + (f" Target delivery **{fmt(policy['delivery_before_construction_days'])} days before construction**."
                       if policy.get('delivery_before_construction_days') is not None else "")])
    elif r.get("rules"):
        doc.extend(["", f"Applied rules — {fmt(r['rules'])}."])
    heading(doc, "2. Project snapshot")
    chars = p.get("benchmark_characteristics", {})
    hours_input = p.get("engineering_hours", {})
    table(doc, ["Characteristic", "Entered information"], [
        ("Project type", info.get("project_type") or info.get("type") or chars.get("project_type")),
        ("Line voltage (kV)", info.get("voltage_kv") or chars.get("voltage_kv") or info.get("voltage")),
        ("Structures / line miles", f"{fmt(hours_input.get('structures'))} structures / {fmt(info.get('line_miles', chars.get('line_miles')))} miles"),
        ("Terrain / fire-threat district", f"{fmt(info.get('terrain', chars.get('terrain')))} / {fmt(info.get('hftd_tier', chars.get('fire_tier')))}"),
        ("Materials / conductor", info.get("conductor") or [i.get("id") for i in p.get("materials", [])]),
        ("Interface / complexity", f"{name(p.get('interface', 'Pending'))} / {r.get('complexity', {}).get('class', 'Pending')}"),
        ("Project engineer", info.get("engineer")),
        ("Outage required / phases", f"{fmt(p.get('outage_required'))} / {fmt(p.get('phase_count'))}"),
        ("PM construction start / in-service target", f"{fmt(r.get('construction_start') or p.get('construction_start'))} / {fmt(p.get('target_in_service'))}"),
    ])


def timeline(doc, r, p):
    heading(doc, "3. Recommended timeline and milestones")
    doc.append("The project manager’s (PM’s) dates appear beside the engineering deadlines and the resource-based forecast. "
               "Gaps use calendar days. A dash means no value was established or the field does not apply.")
    milestones = r.get("milestones", {})
    rows = []
    order = ["kickoff", "engineering_start", "scoping_complete", "design30",
             *[k for k in milestones if k.startswith("permit_ready:")],
             *[k for k in milestones if k.startswith("permit_submit:")],
             "design60", "ifc", "materials_ordered", "materials_delivered", "construction_start", "in_service"]
    for key in dict.fromkeys([*order, *milestones]):
        if key not in milestones:
            continue
        m = milestones[key]
        if key == "ifc" and "external_ifc_forecast" in r:
            rows.append(("Internal IFC / design release", None, m.get("required"), m.get("forecast"),
                         m.get("actual_date"), gap(m.get("days_after_required")), None))
            external_label = "External IFC" + (f" (submitted as “{m['source_label']}”)" if m.get("source_label") else "")
            rows.append((external_label, m.get("submitted"), None, r.get("external_ifc_forecast"),
                         None, None, gap(r.get("external_ifc_days_after_target"))))
            continue
        label = m.get("label") or name(key)
        if m.get("source_label") and m["source_label"].casefold() != str(label).casefold():
            label += f" (submitted as “{m['source_label']}”)"
        actual = m.get("actual_date") or (m.get("forecast_or_actual") if m.get("actual") else None)
        forecast = m.get("forecast", m.get("forecast_or_actual") if not actual else None)
        rows.append((label, m.get("submitted"), m.get("required"), forecast, actual,
                     gap(m.get("days_after_required")), gap(m.get("days_after_submitted"))))
    table(doc, ["Milestone", "PM submitted", "Required", "Forecast", "Actual", "vs. required", "vs. PM"], rows)
    if r.get("external_ifc_forecast_basis"):
        if r.get("policy", {}).get("id") == "meeting_2026_11_13":
            doc.append("The external projection equals physical design completion plus the policy’s calendar-day allowance. The PM comparison uses that paired date.")
        else:
            doc.append("For v2, the external forecast uses the physical design completion date. The allowance sits between the internal deadline and the PM target.")
    doc.append("The acceptance criteria and final name for 60% design await PG&E confirmation.")
    acts = r.get("activity_forecast", {})
    tasks = {t["id"]: t for t in p.get("tasks", [])}
    rows = []
    for key, t in acts.items():
        if key.startswith("delivery:"):
            continue
        inp = tasks.get(key, {})
        if t.get("actual"):
            basis = "Actual finish"
        elif not t.get("finish"):
            basis = "No achievable date"
        elif t.get("confirmed"):
            basis = "Forecast on entered inputs"
        else:
            basis = "Provisional forecast"
        if inp.get("hours") is not None:
            effort = f"{inp['hours']} h • {name(inp.get('resource', 'pending'))}"
        elif inp.get("workdays") is not None:
            effort = f"{inp['workdays']} workdays"
        else:
            effort = "Dated gate" if "gate" in inp else None
        drivers = (t.get("undated_prerequisites") or t.get("controlling_constraints")
                   or t.get("latest_dated_prerequisites") or t.get("depends_on"))
        rows.append((name(key), t.get("start"), t.get("finish"), effort, [name(x) for x in drivers] if drivers else None, basis))
    if rows:
        heading(doc, "Working sequence", 3)
        starts = [t["start"] for t in acts.values() if t.get("start")]
        start = min(starts) if starts else None
        service = milestones.get("in_service", {})
        end = service.get("actual_date") or service.get("forecast") or service.get("forecast_or_actual")
        span = date_span(start, end)
        doc.append(f"First dated work starts **{fmt(start)}**. "
                   + (f"The modeled interval to in-service is **{span} elapsed calendar days**." if span is not None
                      else "An elapsed duration through in-service is pending an achievable finish."))
        table(doc, ["Activity", "Start", "Finish", "Effort or duration", "Driving constraints or predecessors", "Basis"], rows)
    windows = r.get("window_conflicts", {})
    if windows:
        heading(doc, "Windows the plan misses", 3)
        table(doc, ["Activity", "Earliest start", "Finish without window limit", "Window closes", "Gap", "Driving constraints"],
              [(name(k), v.get("earliest_start"), v.get("earliest_finish_without_window"), v.get("window_end"),
                gap(v.get("gap_days")), [name(x) for x in (v.get("constraints") or v.get("controlling_constraints") or [])]) for k,v in windows.items()])


def engineering(doc, r, p):
    heading(doc, "4. Engineering hours and comparisons")
    h = r.get("engineering_hours", {})
    a, t = h.get("interface") or {}, h.get("task_based") or {}
    b = r.get("engineering_breakdown", {})
    qty = p.get("engineering_hours", {}).get("task_quantities", {})
    doc.append("These are two independent estimates of project effort. Their scopes differ, so adding the two totals would count the same work twice.")
    table(doc, ["Approach", "Estimated hours", "Scope and source"], [
        ("v2 structure and interface rates", a.get("expected"), f"{plain_label(a.get('scope', 'Scope pending'))}. T-Line Forecast Agent Knowledge Base v2, §6."),
        ("Counted engineering tasks", t.get("hours"), f"{plain_label(t.get('scope', 'Scope pending'))}. Project Forecast Agent, p. 1.")])
    doc.append(f"Structure estimate before material adjustments **{fmt(a.get('base_hours'))} h**. "
               f"Calculated low / expected / high **{fmt(a.get('low'))} / {fmt(a.get('expected'))} / {fmt(a.get('high'))} h**. "
               "The range reflects the entered rate rules and quantities.")
    if b.get("interface_rate") is not None:
        doc.append(f"Base calculation — {fmt(b.get('interface_quantity'))} structures × {fmt(b['interface_rate'])} h/structure.")
    doc.append("")
    for x in a.get("adders", []):
        doc.append(f"- {fmt(name(x.get('kind')))} — {fmt(x.get('structures'))} affected structures at "
                   f"{fmt(x.get('expected_rate'))} h/structure, with a rate range of {fmt(x.get('low_rate'))}–{fmt(x.get('high_rate'))}.")
    if a.get("unapplied_percentage_ranges") or h.get("open_inputs"):
        unresolved = [a.get("unapplied_percentage_ranges"), *h.get("open_inputs", [])]
        doc.extend(["", f"**Unresolved adjustments or inputs.** {fmt([v for v in unresolved if v])}"])
    rows = []
    rates = {row["activity"]:row["hours_per_unit"] for row in b.get("task_components", [])}
    for k, v in t.get("breakdown", {}).items():
        task, unit = TASKS.get(k, (name(k), "units"))
        n = qty.get(k)
        rate = v/n if isinstance(n, (float,int)) and n and isinstance(v, (float,int)) else None
        rows.append((task, n, unit, rates.get(k, rate), v))
    if rows:
        table(doc, ["Task", "Quantity", "Unit", "Hours per unit", "Hours"], rows)
    if t.get("missing_quantities"):
        doc.append(f"Partial task subtotal **{fmt(t.get('known_hours'))} h**. Missing counts — {fmt(t['missing_quantities'])}.")
    if b.get("phases"):
        heading(doc, "Phase allocation", 3)
        doc.append(f"Selected allocation — {fmt(name(b.get('method')))}. Assigned **{fmt(b.get('allocated_hours'))} h** "
                   f"of **{fmt(b.get('total_hours'))} h**. Hours awaiting allocation **{fmt(b.get('unallocated_hours'))}**.")
        extras = b.get("outside_design_allowances", {})
        table(doc, ["Phase", "Assigned hours", "Allocation evidence", "Outside task-based design estimate"], [
            (name(v.get("phase")), v.get("hours"), v.get("basis"),
             allowance_range(v.get("separate_allowance") or extras.get(v.get("phase")))) for v in b["phases"]])
        if extras:
            doc.append("Sources for the allowances outside counted design tasks — " +
                       fmt(list(dict.fromkeys(v.get("source") for v in extras.values()))) + ".")
        if b.get("method") == "interface" and t.get("hours") is not None:
            doc.append(f"The separate **{fmt(t['hours'])} h** task estimate has no phase split in this allocation. "
                       "Its scope ends at estimate quality checking.")
    else:
        doc.extend(["", "Separate allocations for construction support and closeout have not been established in this run."])
    historical = r.get("historical_comparison", {})
    matches = historical.get("matches") or r.get("supplied_benchmark_refs", [])
    if matches:
        heading(doc, "Comparable projects and benchmark entries", 3)
        doc.append(historical.get("evidence_label", "Published benchmark rates provide a planning comparison. "
                   "Verified actual hours require evidence from an identified project record."))
        if historical.get("entries_considered"):
            doc.append(f"Ranked {historical['entries_considered']} reference entries and selected up to three by project characteristics. "
                       "Size comparisons use the ratio of the smaller to the larger quantity.")
        for m in matches:
            doc.extend(["", f"**#{fmt(m.get('id'))} · {fmt(m.get('name'))}** — {fmt(m.get('hours_per_structure'))} h/structure. "
                        f"Lead category {fmt(m.get('lead_category'))}. Verified actual hours {fmt(m.get('verified_actual_hours'))}."])
            doc.append("")
            for label, v in (("Similarities", m.get("matched")), ("Differences", m.get("differences")),
                             ("Missing evidence", m.get("missing")), ("Comparison", m.get("comparison"))):
                if v:
                    doc.append(f"- {label} — {plain_label(fmt(v))}")
            if m.get("verified_actual_record"):
                doc.append(f"- Verification record — {fmt(m['verified_actual_record'])}")


def resources(doc, r, p):
    heading(doc, "5. Resource plan and stakeholder involvement")
    mode = r.get("delivery_setup", {}).get("contracted_engineering")
    doc.append("Delivery mode — " + ("contracted engineering." if mode else "internal engineering." if mode is False else "pending."))
    loads = r.get("scheduled_hours_by_pool", {})
    pools = p.get("resources", {})
    keys = dict.fromkeys([*pools, *loads])
    if keys:
        table(doc, ["Resource", "Hours per workday", "Hours scheduled", "Availability / commitment"], [
            (name(k), pools.get(k, {}).get("hours_per_workday"), loads.get(k, 0),
             {j: v for j, v in pools.get(k, {}).items() if j in {"available_from", "available_until", "confirmed", "available_to", "available_through"}})
            for k in keys])
        doc.append("Hours scheduled show the effort entered for activities. Capacity and dependencies determine the calendar finish.")
    stakeholders = r.get("stakeholder_reviews", [])
    if stakeholders:
        rows = []
        for s in stakeholders:
            effects = [s.get("effect"), s.get("scope_effect"), s.get("clearance_effect")]
            if s.get("labor_hours") is not None:
                effects.append(f"{s['labor_hours']} hours")
            if s.get("duration_workdays") is not None:
                effects.append(f"{s['duration_workdays']} workdays")
            rows.append((s.get("department"), s.get("status"), name(s.get("review_task")),
                         [name(k) for k in s.get("affected_tasks", [])], [e for e in effects if e],
                         s.get("forecast_finish"), s.get("owner")))
        table(doc, ["Department", "Involvement", "Review task", "Affected tasks", "Entered effects", "Forecast finish", "Owner"], rows)
    fiber = r.get("fiber_review", {})
    if fiber and fiber.get("status") == "required":
        doc.append(f"**Fiber review.** Assigned to {fmt(fiber.get('engineer_review'))}. "
                   f"{fmt(fiber.get('clearance_review')).rstrip('.')}. {fmt(fiber.get('scope_effect')).rstrip('.')}.")
        if fiber.get("decision"):
            doc.append("Engineer determination — " + fmt(fiber["decision"]) + ".")
    contract = r.get("contracting_review", {})
    if contract.get("applicable"):
        doc.extend(["", f"**Contract acquisition.** {fmt(contract.get('method'))}. "
                    f"Calendar allowance {fmt(contract.get('calendar_days'))} days. Vendor ready date {fmt(contract.get('ready_date'))}. "
                    f"Ready task {fmt(name(contract.get('ready_task')))}. Vendor resources {fmt(contract.get('vendor_resources'))}."])
        doc.append(f"Acquisition basis — {fmt(contract.get('source')).rstrip('.')}.")
        doc.append(f"Activities independent of vendor work and acquisition — {fmt([name(x) for x in contract.get('parallel_tasks', [])])}.")


def materials_and_permits(doc, r, p):
    heading(doc, "6. Long-lead materials and procurement")
    materials = r.get("materials", {})
    if not materials:
        doc.append("No material items were entered.")
    for k,m in materials.items():
        item = next((v for v in p.get("materials", []) if v.get("id") == k), {})
        heading(doc, str(item.get("name") or k.upper()), 3)
        table(doc, ["Site need-by entered", "Policy delivery target", "Ordering need-by", "Basis"], [
            (m.get("entered_site_need_by"), m.get("policy_delivery_target"), m.get("need_by"), m.get("need_basis"))])
        table(doc, ["Planning lead (weeks)", "Supplier lead (weeks)", "Shipping treatment", "Unbuffered order-by", "Buffered order-by", "Prior working day if needed"],
              [(m.get("policy_lead_weeks"), m.get("supplier_lead_weeks_entered"),
                (f"{m.get('shipping_basis')} • {m.get('shipping_days')} days" if m.get('shipping_days') is not None else m.get('shipping_basis')),
                m.get("unbuffered_order_by"), m.get("buffered_order_by", m.get("policy_order_by")), m.get("prior_workday_if_needed"))])
        table(doc, ["Order status", "Planned / actual order", "Modeled order", "Expected / actual receipt", "Supplier date confirmed"],
              [(m.get("order_status"), f"{fmt(m.get('planned_order'))} / {fmt(m.get('actual_order'))}",
                m.get("modeled_order"), f"{fmt(m.get('forecast_receipt'))} ({'actual' if m.get('received') else 'forecast'})",
                m.get("supplier_confirmed", m.get("receipt_confirmed")))])
        doc.append(f"Engineering action date — {fmt(m.get('tsp_engineering_start_by')) if m.get('tsp_engineering_start_by') else 'pending definition for this item'}. "
                   f"Release task — {fmt(name(m.get('release_task', item.get('release_task'))))}.")
        if m.get("release_ready") or m.get("earliest_delivery_from_release"):
            doc.append(f"Release ready **{fmt(m.get('release_ready'))}** ({gap(m.get('release_days_after_action'))} against the buffered order date). "
                       f"Ordering at the first available release would give delivery on **{fmt(m.get('earliest_delivery_from_release'))}**.")
    option = r.get("conductor_option_review")
    if option:
        heading(doc, "Reviewed conductor alternative", 3)
        table(doc, ["Workbook and sheet", "Alternative", "Reviewer / decision", "Affected structures", "Material and review task"],
              [(f"{fmt(option.get('source_workbook'))} / {fmt(option.get('worksheet'))}", option.get("alternative"),
                f"{fmt(option.get('reviewer'))} / {fmt(option.get('review_status'))}", option.get("affected_structures"),
                [option.get("material_id"), option.get("standards_review_task")])])
        if option.get("issues"):
            doc.append("Items to resolve — " + fmt(option["issues"]))
    heading(doc, "7. Permitting")
    permits = p.get("permits")
    if permits:
        milestones, acts = r.get("milestones", {}), r.get("activity_forecast", {})
        rows = []
        for v in permits:
            k = v["id"]
            gate = acts.get(v.get("approval_task"), {})
            submit = milestones.get(f"permit_submit:{k}", {})
            ready = milestones.get(f"permit_ready:{k}", {})
            approval = gate.get("finish")
            submitted = submit.get("actual_date") or submit.get("forecast") or submit.get("forecast_or_actual")
            span = date_span(submitted, approval)
            rows.append((k, v.get("category"), ready.get("required"), submit.get("required"), approval,
                         f"{span} elapsed days" if span is not None else None,
                         "Actual" if gate.get("actual") else "Confirmed input" if gate.get("confirmed") else "Awaiting confirmation",
                         name(v.get("needed_for", "Pending"))))
        table(doc, ["Permit", "Class", "Package due", "Submit by", "Approval date", "Modeled review", "Approval basis", "Needed for"], rows)
    else:
        doc.append("No permit records supplied. Permitting applicability requires engineer review.")


def risks_and_review(doc, r):
    heading(doc, "8. Risks and roadblocks")
    risks, review = r.get("risks", []), r.get("review", {})
    doc.append("The risk ID links each finding to its review record. Days at risk describe that issue and may overlap across issues.")
    if not risks:
        doc.append("No risk entries in this run.")
    for level in dict.fromkeys(x.get("level", "review") for x in risks):
        heading(doc, {"blocking": "Blocking issues", "review": "Items requiring review", "warning": "Planning warnings"}.get(level, name(level)), 3)
        for x in (x for x in risks if x.get("level", "review") == level):
            doc.extend([f"**{fmt(name(x.get('target')))}** — {fmt(x.get('message'))}  ",
                        f"Risk ID <code>{fmt(x.get('id'))}</code> · {fmt(name(x.get('category', 'pending')))} · "
                        f"{fmt(x.get('origin'))} · {fmt(x.get('review_status', 'pending'))}.  ",
                        f"Evidence — {fmt(x.get('evidence')).rstrip('.')}. Affected milestone — {fmt(name(x.get('affected_milestone', 'pending')))}. "
                        f"Impact — {fmt(x.get('impact') or x.get('calendar_days')).rstrip('.')}. Likelihood — {fmt(x.get('likelihood', 'Pending'))}.  ",
                        f"**Action** — {fmt(x.get('action'))} **Proposed owner** — {fmt(x.get('owner'))}.", ""])
    heading(doc, "9. Next steps and engineer review")
    if review.get("acknowledgment_required"):
        doc.append(f"**Engineer acknowledgment is required for {len(review['acknowledgment_required'])} active "
                   f"{'conflict' if len(review['acknowledgment_required']) == 1 else 'conflicts'}.** "
                   "Use the risk IDs above to record the decision and reason.")
    if risks:
        prioritized = []
        for x in risks:
            pair = (x.get('action'), x.get('owner'))
            if pair not in prioritized:
                prioritized.append(pair)
            if len(prioritized) == 3:
                break
        doc.append("")
        for action,owner in prioritized:
            doc.append(f"- {fmt(owner)} — {fmt(action)}")
    doc.extend(["", f"Project engineer decision — **{fmt(review.get('status', 'Pending'))}**."])
    if review.get("reviewer"):
        doc.append(f"Reviewed by {fmt(review['reviewer'])} on {fmt(review.get('reviewed_on'))}. "
                   f"Reason — {fmt(review.get('reason')).rstrip('.')}.")
    if review.get("acknowledged_risks"):
        doc.append("Acknowledged IDs — " + fmt(review["acknowledged_risks"]) + ".")
    history = r.get("revision_history", [])
    if history:
        heading(doc, "Revision record", 3)
        for event in history:
            doc.append(f"**{fmt(event.get('reviewed_on'))} · {fmt(event.get('reviewer'))} · {fmt(event.get('decision'))}.** "
                       f"{fmt(event.get('prior_run_id'))} → {fmt(event.get('run_id'))}. {fmt(event.get('reason'))}")
            for change in event.get("changes", []):
                doc.append(f"- {fmt(change.get('path'))} — {fmt(change.get('before'))} → {fmt(change.get('after'))}")
            doc.extend([f"- Added risk IDs — {fmt(event.get('added_risks'))}. Resolved IDs — {fmt(event.get('resolved_risks'))}.",
                        f"- Acknowledged IDs — {fmt(event.get('acknowledged_risks'))}.", ""])


def render_report(report):
    """Return a Markdown review document. All values come from this run's record."""
    doc = []
    project = {key: value for key, value in report.get("input_snapshot", {}).items() if value is not None}
    executive(doc, report, project)
    timeline(doc, report, project)
    engineering(doc, report, project)
    resources(doc, report, project)
    materials_and_permits(doc, report, project)
    risks_and_review(doc, report)
    heading(doc, "10. Assumptions and source record")
    for item in [*report.get("policy", {}).get("assumptions", []), *report.get("input_assumptions", [])]:
        doc.append("- " + fmt(item))
    sources = dict(report.get("source_documents", {}))
    comparator_source = report.get("historical_comparison", {}).get("source")
    if comparator_source:
        sources["benchmark entries"] = comparator_source
    if sources:
        table(doc, ["Evidence used", "Document or source"], [(name(k), v) for k,v in sources.items()])
    return re.sub(r"\n{3,}", "\n\n", "\n".join(doc)).rstrip() + "\n"
