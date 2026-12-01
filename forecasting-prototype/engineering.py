"""Engineering inputs, sourced reference cases, and reviewable planning assumptions."""

from copy import deepcopy
from datetime import date, timedelta
import json
import math
from pathlib import Path


DEPARTMENTS = (
    "Transmission planning", "Distribution planning", "Transmission operations",
    "Distribution operations", "Fiber engineering", "Substation engineering",
)
PHASES = ("scoping", "design30", "design60", "ifc", "construction_support", "closeout")
TASK_UNITS = {
    "existing_poles": "assessed poles (existing model and quality check)",
    "replacement_poles": "replacement poles (design and quality check)",
    "estimate_qc_poles": "poles in estimate quality check",
    "sketches_to_draft": "construction sketches drafted",
    "sheets_to_check": "sketch sheets checked",
}
BENCHMARK_PATH = Path(__file__).with_name("benchmarks.json")


def _key(value):
    return str(value).strip().lower().replace("_", " ").replace("-", " ")


def _number(value, label, integer=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0 or integer and value != int(value)):
        raise ValueError(f"{label} requires a nonnegative {'whole ' if integer else ''}number")
    return value


def _risk(target, code, message, action, **details):
    return {"level": "review", "code": code, "target": target, "message": message,
            "action": action, "calendar_days": None, **details}


def _link(tasks, dependent, prerequisite):
    if dependent not in tasks or prerequisite not in tasks:
        raise ValueError(f"Unknown task in link: {prerequisite} -> {dependent}")
    if dependent == prerequisite:
        raise ValueError(f"Task {dependent} cannot depend on itself")
    predecessors = tasks[dependent].setdefault("depends_on", [])
    if prerequisite not in predecessors:
        predecessors.append(prerequisite)


def _add_task(project, tasks, task):
    if task["id"] in tasks:
        raise ValueError(f"Generated task ID already exists: {task['id']}")
    project.setdefault("tasks", []).append(task)
    tasks[task["id"]] = task


def _stakeholders(project, tasks, risks):
    mapped = {}
    other = []
    aliases = {_key(name): name for name in DEPARTMENTS}
    aliases["fiber"] = "Fiber engineering"
    for row in project.get("stakeholders", []):
        # Some v2 cases say 'Distribution' without distinguishing planning and operations.
        name = row.get("name") or row.get("department")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Stakeholder requires a department name")
        row.setdefault("name", name)
        department = aliases.get(_key(name))
        involved = row.get("involved")
        if involved is not None and type(involved) is not bool:
            raise ValueError(f"{name}: involved must be true, false, or null")
        if department is None:
            other.append(deepcopy(row))
            continue
        if department in mapped:
            raise ValueError(f"Duplicate stakeholder department: {department}")
        mapped[department] = row

    reviews = []
    for department in DEPARTMENTS:
        row = mapped.get(department, {})
        involved = row.get("involved")
        status = {True: "required", False: "not required", None: "pending"}[involved]
        affected = row.get("affected_tasks", [])
        if not isinstance(affected, list) or any(not isinstance(key, str) for key in affected):
            raise ValueError(f"{department}: affected_tasks requires a list of task IDs")
        affected = list(dict.fromkeys(affected))
        if row.get("needed_for"):
            destination = project.get("milestone_tasks", {}).get(row["needed_for"])
            if destination and destination != row.get("review_task") and destination not in affected:
                affected.append(destination)
        review = row.get("review_task")
        modes = [key for key in ("duration_workdays", "labor_hours", "gate_date") if row.get(key) is not None]
        if len(modes) > 1 or (modes and review in tasks):
            raise ValueError(f"{department}: reference an existing review or define one duration, labor quantity, or gate")
        if involved and (modes or affected) and review not in tasks:
            review = review or "review_" + _key(department).replace(" ", "_")
            activity = {"id": review, "depends_on": list(row.get("depends_on", []))}
            if "duration_workdays" in modes:
                activity["workdays"] = _number(row["duration_workdays"], review, integer=True)
            elif "labor_hours" in modes:
                resource = row.get("resource")
                if resource not in project.get("resources", {}):
                    raise ValueError(f"{department}: select an existing pool for review labor")
                activity.update(hours=_number(row["labor_hours"], review), resource=resource)
            else:
                activity["gate"] = {"date": row.get("gate_date"), "confirmed": row.get("confirmed") is True}
            _add_task(project, tasks, activity)
            row["review_task"] = review
        if involved and review in tasks:
            for target in affected:
                _link(tasks, target, review)
        if involved and not (review in tasks and (affected or any(
                review in task.get("depends_on", []) for task in tasks.values()) or
                review in project.get("milestone_tasks", {}).values())):
            risks.append(_risk(department, "stakeholder_effect_pending",
                               "Required involvement has no linked review and downstream activity.",
                               "Enter the review, work or clearance effect and its dependent activity.",
                               owner=row.get("owner"), affected_milestone=row.get("needed_for")))
        existing = tasks.get(review, {}) if involved else {}
        reviews.append({
            "department": department, "status": status, "owner": row.get("owner"),
            "review_task": review if involved else None, "affected_tasks": affected if involved else [],
            "effect": row.get("effect") if involved else None,
            "scope_effect": row.get("scope_effect") if involved else None,
            "clearance_effect": row.get("clearance_effect") if involved else None,
            "labor_hours": existing.get("hours"), "duration_workdays": existing.get("workdays"),
            "resource": existing.get("resource"), "needed_for": row.get("needed_for"),
        })
    pending = [row["department"] for row in reviews if row["status"] == "pending"]
    if pending:
        risks.append(_risk("stakeholders", "stakeholder_inputs_pending",
                           "Involvement is unanswered for " + ", ".join(pending) + ".",
                           "Record required or not required with each department."))
    fiber = next(row for row in reviews if row["department"] == "Fiber engineering")
    fiber_result = {"status": fiber["status"], "engineer_review": None,
                    "clearance_review": None, "scope_effect": None}
    if fiber["status"] == "required":
        fiber_result.update(engineer_review="Project engineer and Fiber engineering",
                            clearance_review="Review applicable GO 95 clearances with the engineer.",
                            scope_effect="Check whether pole replacement quantities or review work change.")
        decision = mapped["Fiber engineering"].get("engineer_decision")
        if decision:
            if not all(isinstance(decision.get(key), str) and decision[key].strip()
                       for key in ("reviewer", "disposition", "date")):
                raise ValueError("Fiber decision requires reviewer, disposition, and date")
            if date.fromisoformat(decision["date"]) > date.fromisoformat(project["as_of"]):
                raise ValueError("Fiber decision date cannot be later than the forecast date")
            fiber_result["decision"] = deepcopy(decision)
        else:
            risks.append(_risk("Fiber engineering", "fiber_clearance_review",
                               "GO 95 clearance and possible pole replacements await engineering review.",
                               "Record the engineer's determination and revise quantities and linked tasks if needed.",
                               owner=fiber.get("owner") or "Project engineer and Fiber engineering",
                               affected_milestone=fiber.get("needed_for")))
    return reviews, other, fiber_result


def _contract(project, rules, tasks, risks):
    enabled = project.get("contracted_engineering", False)
    if type(enabled) is not bool:
        raise ValueError("contracted_engineering must be true or false")
    active = project.get("policy", "v2")
    policy = rules.get("policies", {}).get(active, {})
    contract = project.get("contract", {})
    pools = {key: value for key, value in project.get("resources", {}).items() if value.get("contracted")}
    vendor_work = [key for key, task in tasks.items() if task.get("resource") in pools and not task.get("actual_finish")]
    result = {
        "applicable": enabled, "method": "internal" if not enabled else "entered vendor availability",
        "calendar_days": None, "allowance_months": None, "ready_date": None,
        "ready_task": None, "ready_tasks": [], "vendor_tasks": vendor_work,
        "vendor_resources": deepcopy(pools), "source": None, "parallel_tasks": [],
    }
    if not enabled:
        return result
    explicit = contract.get("acquisition_tasks", [])
    if not isinstance(explicit, list) or any(not isinstance(key, str) for key in explicit):
        raise ValueError("contract.acquisition_tasks requires a list of acquisition task IDs")
    explicit = list(explicit) + [key for key, task in tasks.items() if task.get("role") == "contract_acquisition"]
    if contract.get("acquisition_complete_task"):
        explicit.append(contract["acquisition_complete_task"])
    explicit = list(dict.fromkeys(explicit))
    if any(key not in tasks for key in explicit):
        raise ValueError("Explicit acquisition activities must reference existing tasks")
    ready_tasks = list(explicit)
    if explicit:
        if set(explicit) & set(vendor_work):
            raise ValueError("Assign contract-acquisition work to a pool available before contract award")
        result.update(method="entered acquisition activities", calendar_days=0,
                      source="Project engineer's dated acquisition activities")
    elif policy.get("contractor_allowance_days") is not None:
        duration = _number(policy["contractor_allowance_days"], "contractor allowance days", integer=True)
        start = contract.get("acquisition_start")
        ready = date.fromisoformat(start) + timedelta(days=duration) if start else None
        key = "contract_acquisition_ready"
        # This date is the end of acquisition, not an additional vendor staffing delay.
        # A provisional acquisition that could already have finished still needs confirmation.
        as_of = date.fromisoformat(project["as_of"])
        gate_date = max(ready, as_of) if ready else None
        if ready and ready < as_of:
            risks.append(_risk("contract acquisition", "contract_award_elapsed",
                               "The provisional award date has passed without an entered actual award.",
                               "Record actual award or obtain an updated acquisition schedule."))
        _add_task(project, tasks, {"id": key, "gate": {"date": gate_date.isoformat() if gate_date else None,
                                                       "confirmed": False}})
        ready_tasks.append(key)
        result.update(method="provisional elapsed allowance", ready_date=ready, calendar_days=duration,
                      allowance_months=policy.get("contractor_allowance_months"),
                      source="Nov 13 AI-generated meeting notes. Default conversion: 3.5 × 365.25 / 12 = "
                             "106.53 days, rounded down to 106 calendar days as a prototype assumption "
                             "for scope preparation, solicitation, vendor response and acquisition.")
        if not start:
            risks.append(_risk("contract acquisition", "contract_start_unknown",
                               "Contract-acquisition work has no start date.",
                               "Enter its start or provide the dated acquisition activities."))
    for task_id in vendor_work:
        for key in ready_tasks:
            _link(tasks, task_id, key)
    for pool, data in pools.items():
        assigned = [key for key in vendor_work if tasks[key].get("resource") == pool]
        missing = [key for key in ("hours_per_workday", "available_from") if data.get(key) is None]
        if missing and assigned:
            key = "vendor_inputs_" + pool
            _add_task(project, tasks, {"id": key, "gate": {"date": None, "confirmed": False}})
            for task_id in assigned:
                _link(tasks, task_id, key)
            risks.append(_risk(pool, "vendor_availability_missing", "Vendor input is missing: " + ", ".join(missing),
                               "Enter the vendor start date and productive hours per workday."))
    result["ready_tasks"] = ready_tasks
    result["ready_task"] = ready_tasks[-1] if ready_tasks else None
    return result


def prepare_project(project, rules):
    """Build a private scheduling copy, keeping the original submission available for audit."""
    working = deepcopy(project)
    tasks = {task["id"]: task for task in working.get("tasks", [])}
    risks = []
    reviews, other, fiber = _stakeholders(working, tasks, risks)
    contract = _contract(working, rules, tasks, risks)
    return working, {"stakeholder_reviews": reviews, "legacy_stakeholder_inputs": other,
                     "fiber_review": fiber, "contracting_review": contract,
                     "additional_risks": risks, "_rules": rules}


def _project_characteristics(project):
    given = project.get("benchmark_characteristics", {})
    permits = project.get("permits")
    permit = None if permits is None else [row["category"] for row in permits] or ["None"]
    materials = project.get("materials")
    return {
        "project_type": given.get("project_type"), "voltage_kv": given.get("voltage_kv"),
        "structures": project.get("engineering_hours", {}).get("structures"),
        "line_miles": given.get("line_miles"), "terrain": given.get("terrain"),
        "fire_tier": given.get("fire_tier"), "permit": permit, "interface": project.get("interface"),
        "materials": None if materials is None else [row["kind"] for row in materials],
    }


def _similarity(field, requested, reference):
    if field in ("structures", "line_miles"):
        a = _number(requested, field)
        b = reference
        return min(a, b) / max(a, b) if max(a, b) else 1
    a = {_key(x) for x in (requested if isinstance(requested, list) else [requested])}
    b = {_key(x) for x in (reference if isinstance(reference, list) else [reference])}
    if field == "materials":
        # A seed material tag is evidence of a match; an unlabeled material is unknown.
        if "seeco switch" in a:
            a.add("switch")
        return float(bool(a & b))
    if field == "permit":
        return float(a == b)
    return float(bool(a & b))


def _references(project):
    table = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
    projects = table["projects"]
    known_ids = {row["id"] for row in projects}
    actuals = {}
    for entry in project.get("verified_historical_actuals", []):
        key = entry["benchmark_id"]
        if type(key) is not int or key not in known_ids or key in actuals:
            raise ValueError(f"Unknown or duplicate actuals benchmark ID: {key}")
        if (entry.get("verified") is not True or not entry.get("source")
                or not entry.get("scope") or not entry.get("verified_by")):
            raise ValueError("Historical actuals require verification, verifier, source record and labor scope")
        quantity = _number(entry["structures"], "actual structures", integer=True)
        if quantity == 0:
            raise ValueError("Actual structure count must be positive for comparison")
        measured = _number(entry["actual_hours"], "actual historical hours")
        actuals[key] = dict(entry, measured_hours_per_structure=measured / quantity)
    requested = _project_characteristics(project)
    count = sum(v is not None for v in requested.values())
    scored = []
    for row in projects:
        exact, differences, missing, relative = [], [], [], []
        score = 0
        for field, our_value in requested.items():
            theirs = row[field]
            if our_value is None or theirs is None:
                why = "project input missing" if our_value is None else "benchmark field unavailable"
                missing.append(f"{field}: {why}")
                continue
            weight = _similarity(field, our_value, theirs)
            score += weight
            display = ", ".join(map(str, theirs)) if isinstance(theirs, list) else str(theirs)
            if weight == 1:
                exact.append(f"{field}: {display}")
            else:
                value = ", ".join(map(str, our_value)) if isinstance(our_value, list) else str(our_value)
                differences.append(f"{field}: project {value}, benchmark {display}")
                if weight and field in ("structures", "line_miles"):
                    relative.append(f"{field}: {weight:.0%} size similarity")
        actual = actuals.get(row["id"])
        ranked = {key: row[key] for key in ("id", "name", "hours_per_structure", "lead_category", "source_page")}
        ranked.update(score=round(score / count, 4) if count else None, matched=exact,
                      differences=differences, missing=missing, verified_actual_hours=actual["actual_hours"] if actual else None,
                      verified_actual_record=actual,
                      reason="; ".join(exact + relative) or "No fields align on the supplied evidence.")
        if score:
            scored.append((score, row["id"], ranked))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return {
        "entries_considered": len(projects), "source": table["source"], "evidence_label": table["evidence"],
        "selection_method": "Prototype ranks up to three references with positive evidence. Each supplied field has "
                            "equal weight. Structures and miles use smaller/larger; categories use agreement. "
                            "An unreported seed field earns no match. The score measures similarity, not probability.",
        "material_basis": table["material_basis"], "project_characteristics": requested,
        "matches": [entry[2] for entry in scored[:3]], "verified_actuals": list(actuals.values()),
    }


def _hour_detail(project, original_hours, rules, risks):
    inputs = project.get("engineering_hours", {})
    estimates = deepcopy(original_hours)
    estimate = estimates.get("interface")
    pending_adders = []
    selected_materials = {row["kind"] for row in project.get("materials", [])}
    affected = {"frp": {"frp"}, "specialty_steel": {"tsp", "ldsp_meyer", "ldsp_valmont", "specialty_steel"},
                "advanced_conductor": {"advanced_conductor"}}
    for name, kinds in affected.items():
        if kinds & selected_materials and name not in inputs.get("material_adders", {}):
            pending_adders.append(name)
    if pending_adders:
        estimates["open_inputs"].append("Confirm affected structure counts (or enter zero) for " + ", ".join(pending_adders) + ".")
        if estimate:
            estimate.setdefault("material_adjusted_subtotal", {key: estimate[key] for key in ("low", "expected", "high")})
            estimate.update(low=None, expected=None, high=None)
        risks.append(_risk("engineering hours", "material_hours_scope_pending",
                           "Material scope has no entered affected-structure count for " + ", ".join(pending_adders) + ".",
                           "Confirm quantities and check for overlapping material adjustments."))
    allocation = inputs.get("phase_allocation", {})
    method = allocation.get("method", "task_based")
    if method not in {"interface", "task_based"}:
        raise ValueError("Phase method must be interface or task_based")
    task_based = estimates.get("task_based") or {}
    chosen = (estimate or {}).get("expected") if method == "interface" else task_based.get("hours")
    entered = allocation.get("hours", {})
    if set(entered) - set(PHASES):
        raise ValueError("Unrecognized engineering phase in allocation")
    if entered and not allocation.get("source"):
        raise ValueError("Entered phase allocations require a source or engineer's assumption")
    allocated = sum(_number(value, key) for key, value in entered.items() if value is not None)
    if chosen is not None and allocated > chosen + 1e-8:
        raise ValueError("Entered phase hours exceed the selected total; use a consistent scope and rounding basis")
    if method == "task_based" and any(entered.get(key) is not None for key in ("construction_support", "closeout")):
        raise ValueError("Construction support and closeout belong outside the task-based design total")
    extra = inputs.get("outside_design_allowances", {})
    if set(extra) - {"construction_support", "closeout"}:
        raise ValueError("Outside-design allowances cover only construction_support and closeout")
    for phase, bound in extra.items():
        if not bound.get("source"):
            raise ValueError(f"{phase} allowance requires a source")
        low, high = _number(bound["low"], phase), _number(bound["high"], phase)
        if low > high:
            raise ValueError(f"{phase} allowance has reversed bounds")
    phases = []
    for phase in PHASES:
        value = entered.get(phase)
        basis = allocation.get("source") if value is not None else "Phase split pending."
        outside = method == "task_based" and phase in {"construction_support", "closeout"}
        if outside:
            basis = "Outside the task-based design scope."
        phases.append({"phase": phase, "hours": value, "basis": basis, "outside_selected_scope": outside,
                       "separate_allowance": extra.get(phase)})
    components = [{"activity": key, "quantity": inputs["task_quantities"][key], "unit": TASK_UNITS[key],
                   "hours_per_unit": rules["task_rates"][key], "hours": value}
                  for key, value in task_based.get("breakdown", {}).items()]
    additions = []
    if estimate:
        for item in estimate["adders"]:
            additions.append({**item, "unit": "hours per affected structure",
                              "hours_low": item["structures"] * item["low_rate"],
                              "hours_high": item["structures"] * item["high_rate"]})
    detail = {
        "method": method, "total_hours": chosen, "allocated_hours": allocated,
        "unallocated_hours": None if chosen is None else max(0, chosen - allocated), "phases": phases,
        "scope": (estimate or {}).get("scope") if method == "interface" else task_based.get("scope"),
        "interface_scope": (estimate or {}).get("scope"), "task_scope": task_based.get("scope"),
        "task_components": components, "sources": {key: rules["sources"].get(key) for key in ("hours", "tasks")},
        "interface_quantity": inputs.get("structures"), "interface_unit": "hours per structure",
        "interface_rate": rules["interface_hours"].get((estimate or {}).get("rate_key")),
        "adders": additions, "unresolved_affected_structure_counts": pending_adders,
        "unapplied_percentage_ranges": (estimate or {}).get("unapplied_percentage_ranges", {}),
        "outside_design_allowances": extra, "open_inputs": list(estimates["open_inputs"]),
    }
    if any(row["hours"] is None and not row["outside_selected_scope"] for row in phases):
        detail["open_inputs"].append("Confirm the allocation of the selected total across engineering phases.")
    return estimates, detail


def _conductor(project, risks):
    option = project.get("conductor_option")
    if not option:
        return None
    status = option.get("review_status", "pending")
    if status not in {"confirmed", "pending"}:
        raise ValueError("Conductor option review_status must be pending or confirmed")
    if status == "confirmed" and any(not option.get(key) for key in (
            "reviewer", "source_workbook", "worksheet", "alternative")):
        raise ValueError("A confirmed conductor option requires reviewer, workbook, worksheet, and alternative")
    quantity = option.get("affected_structures")
    if quantity is not None:
        _number(quantity, "conductor option affected structures", integer=True)
    material = next((row for row in project.get("materials", []) if row["id"] == option.get("material_id")), {})
    issues = []
    if status != "confirmed":
        issues.append("Engineer confirmation pending.")
    if material.get("kind") != "advanced_conductor":
        issues.append("Link an advanced-conductor material entry.")
    adder = project.get("engineering_hours", {}).get("material_adders", {}).get("advanced_conductor", {})
    if quantity is None or quantity != adder.get("structures"):
        issues.append("Reconcile reviewed affected structures with the hours input.")
    review_task = option.get("standards_review_task")
    if not review_task or material.get("standards_review_task") != review_task or not any(
            row["id"] == review_task for row in project.get("tasks", [])):
        issues.append("Link the reviewed alternative to a scheduled standards review.")
    if issues:
        risks.append(_risk("conductor option", "conductor_option_review", " ".join(issues),
                           "Reconcile the engineer-reviewed workbook decision with project quantities, material and review work."))
    return {**deepcopy(option), "review_status": status, "issues": issues,
            "integration": "Engineer records the workbook decision and transfers quantities, supplier lead and "
                           "standards review into the project inputs. The workbook is not executed."}


def engineering_details(project, base_report, metadata):
    """Add reviewable engineering outputs to a completed schedule without changing its inputs."""
    rules = metadata["_rules"]
    output = deepcopy({key: value for key, value in metadata.items() if key != "_rules"})
    risks = output["additional_risks"]
    work = base_report["activity_forecast"]
    for row in output["stakeholder_reviews"]:
        task = work.get(row["review_task"], {})
        row["forecast_finish"] = task.get("finish")
        row["confirmed_dependencies"] = task.get("confirmed")
        if task:
            linked = [key for key, activity in work.items() if row["review_task"] in activity.get("depends_on", [])]
            row["affected_tasks"] = list(dict.fromkeys(row["affected_tasks"] + linked))
    contract = output["contracting_review"]
    if contract["applicable"]:
        ready = [work[task].get("finish") for task in contract["ready_tasks"]]
        if ready and all(ready) and contract["method"] == "entered acquisition activities":
            contract["ready_date"] = max(ready)
        # Identify schedule paths independent of contract acquisition and vendor work.
        protected = set(contract["ready_tasks"] + contract["vendor_tasks"])
        pending = list(protected)
        while pending:
            parent = pending.pop()
            for key, task in work.items():
                if key not in protected and parent in task.get("depends_on", []):
                    protected.add(key)
                    pending.append(key)
        # Activities feeding award are acquisition prerequisites, even if only the final
        # award gate was identified as the acquisition activity in the project file.
        upstream = set()
        pending = list(contract["ready_tasks"])
        while pending:
            key = pending.pop()
            if key not in upstream:
                upstream.add(key)
                pending.extend(work[key].get("depends_on", []))
        protected.update(upstream)
        contract["parallel_tasks"] = [key for key in work if key not in protected and not key.startswith("vendor_inputs_")]
    estimates, detail = _hour_detail(project, base_report["engineering_hours"], rules, risks)
    output.update(historical_comparison=_references(project), engineering_breakdown=detail,
                  engineering_hours=estimates, conductor_option_review=_conductor(project, risks))
    return output
