"""Run with: python3 forecast.py examples/north-valley.json"""

import argparse
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
import json
import math
from pathlib import Path
import sys


DAY = timedelta(days=1)
MILESTONES = ("scoping_complete", "design30", "design60", "ifc")
LABELS = {
    "kickoff": "Project kickoff", "engineering_start": "Engineering start / 0% design",
    "scoping_complete": "Scoping complete", "design30": "Walkdown / 30% design",
    "design60": "60% design (name and deliverable pending PG&E confirmation)",
    "ifc": "Issued for Construction (IFC)", "materials_ordered": "Materials ordered",
    "materials_delivered": "Materials delivered", "construction_start": "Construction start",
    "in_service": "In service",
}
RULES_PATH = Path(__file__).with_name("rules.json")


def day(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Expected YYYY-MM-DD, received {value!r}")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError(f"Expected YYYY-MM-DD, received {value!r}")
    return parsed


def number(value, label, *, integer=False, positive=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value < 0 or (positive and value == 0)
            or (integer and value != int(value))):
        raise ValueError(f"Invalid quantity for {label}: {value!r}")
    return int(value) if integer else value


def unique_rows(rows, label):
    result = {}
    for row in rows:
        key = row["id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError(f"Invalid or duplicate {label} ID: {key!r}")
        result[key] = row
    return result


def complexity(project, materials, permits):
    """Implement supplied triggers; surface cases with undefined classification."""
    signals = project.get("complexity_inputs", {})
    for key in ("routine_pole_replacement", "tier3", "mountainous", "major_relocation_or_new_line"):
        if signals.get(key) is not None and type(signals[key]) is not bool:
            raise ValueError(f"{key} must be true, false, or omitted")
    outage = project.get("outage_required")
    if outage is not None and type(outage) is not bool:
        raise ValueError("outage_required must be true, false, or omitted")
    phases = project.get("phase_count")
    if phases is not None:
        phases = number(phases, "phase_count", integer=True)
    permit_known = "permits" in project
    categories = {row["category"] for row in permits.values()}
    material_known = "materials" in project
    kinds = {row["kind"] for row in materials.values()}
    interface = project.get("interface")
    agency = "agency_heavy" in categories
    high = [
        label for condition, label in (
            (signals.get("tier3"), "Tier 3"),
            (signals.get("mountainous"), "mountainous terrain"),
            (agency, "agency-heavy permit"),
            (outage, "outage"),
            (bool(materials), "listed long-lead material"),
            (interface in {"distribution", "distribution_fiber"}, "distribution/fiber interface"),
            (phases is not None and phases > 4, "more than four phases"),
        ) if condition
    ]
    very_high = [
        label for condition, label in (
            ("tsp" in kinds, "TSP"),
            ("advanced_conductor" in kinds, "advanced conductor"),
            (signals.get("major_relocation_or_new_line"), "major relocation/new line"),
            (any(row.get("wetland_or_sensitive") is True for row in permits.values()), "wetland or sensitive scope"),
            (agency and signals.get("tier3"), "agency-heavy permit and Tier 3"),
            (interface == "distribution_fiber", "transmission, distribution and fiber"),
        ) if condition
    ]
    if very_high:
        inferred = "very_high"
    elif len(high) >= 2:
        inferred = "high"
    elif (not high and signals.get("routine_pole_replacement") is True
          and categories == {"standard"} and interface == "transmission"
          and phases is not None and phases <= 3 and permit_known and material_known
          and outage is False and signals.get("tier3") is False
          and signals.get("mountainous") is False
          and signals.get("major_relocation_or_new_line") is False):
        inferred = "standard"
    else:
        inferred = None
    override = project.get("complexity_override")
    if override and (not override.get("class") or not override.get("reason")):
        raise ValueError("complexity_override requires class and reason")
    return {
        "class": override["class"] if override else inferred,
        "inferred_class": inferred, "override": override, "high_triggers": high,
        "very_high_triggers": very_high,
        "open_policy": "PG&E has not specified the large-structure-count threshold.",
    }


def hours(project, rules):
    inputs = project.get("engineering_hours", {})
    quantity = inputs.get("structures")
    rate_key = inputs.get("rate", project.get("interface"))
    if rate_key is not None and rate_key not in rules["interface_hours"]:
        raise ValueError(f"Unrecognized engineering-hour rate: {rate_key}")
    result = {"interface": None, "task_based": None, "open_inputs": []}
    if quantity is not None and rate_key is not None:
        qty = number(quantity, "engineering_hours.structures", integer=True)
        base = qty * rules["interface_hours"][rate_key]
        estimate = {"rate_key": rate_key, "base_hours": base, "low": base, "expected": base, "high": base,
                    "adders": [], "scope": inputs.get("scope")}
        for kind, adder in inputs.get("material_adders", {}).items():
            low, high = rules["adder_hours"][kind]
            affected = number(adder["structures"], kind, integer=True)
            if affected > qty:
                raise ValueError(f"{kind} impacts more structures than the estimate covers")
            point = adder.get("expected_rate", low if low == high else None)
            if point is not None and not low <= number(point, f"{kind} expected rate") <= high:
                raise ValueError(f"{kind} rate outside supplied range")
            estimate["adders"].append({"kind": kind, "structures": affected, "low_rate": low,
                                       "expected_rate": point, "high_rate": high})
            estimate["low"] += affected * low
            estimate["high"] += affected * high
            if affected and estimate["expected"] is not None:
                estimate["expected"] = None if point is None else estimate["expected"] + affected * point
        applicable = set(inputs.get("percentage_triggers", []))
        relevant = project.get("complexity_inputs", {})
        if any(item["category"] == "agency_heavy" for item in project.get("permits", [])):
            applicable.add("agency_heavy")
        if relevant.get("tier3") or relevant.get("mountainous"):
            applicable.add("tier3_or_mountainous")
        estimate["unapplied_percentage_ranges"] = {
            key: rules["adder_percent"][key] for key in sorted(applicable)
        }
        if applicable:
            estimate["material_adjusted_subtotal"] = {key: estimate[key] for key in ("low", "expected", "high")}
            estimate.update(low=None, expected=None, high=None)
            result["open_inputs"].append("Confirm the basis and combination of applicable percentage adders.")
        elif estimate["expected"] is None:
            result["open_inputs"].append("Choose a documented expected rate for ranged material adders.")
        result["interface"] = estimate
    else:
        result["open_inputs"].append("Provide structure quantity and a baseline rate to estimate interface hours.")
    tasks = inputs.get("task_quantities", {})
    if tasks:
        rates = rules["task_rates"]
        unknown = set(tasks) - rates.keys()
        if unknown:
            raise ValueError(f"Unknown task quantities: {', '.join(sorted(unknown))}")
        breakdown = {key: number(tasks[key], key, integer=True) * rates[key] for key in tasks}
        missing = sorted(rates.keys() - tasks.keys())
        if missing:
            result["open_inputs"].append("Confirm all task quantities, using explicit zero where appropriate.")
        result["task_based"] = {"hours": None if missing else sum(breakdown.values()),
                                "known_hours": sum(breakdown.values()), "breakdown": breakdown,
                                "missing_quantities": missing, "scope": inputs.get("task_scope")}
    return result


class _ScheduleForecast:
    def __init__(self, project, rules):
        self.project = project
        self.rules = rules
        policy_id = project.get("policy", "v2")
        if policy_id not in rules["policies"]:
            raise ValueError(f"Unknown scheduling policy: {policy_id}")
        self.policy = {"id": policy_id, **rules["policies"][policy_id]}
        for key in ("ifc_buffer_days", "procurement_buffer_days"):
            self.policy[key] = number(self.policy[key], f"{policy_id}.{key}", integer=True)
        if self.policy["delivery_before_construction_days"] is not None:
            key = "delivery_before_construction_days"
            self.policy[key] = number(self.policy[key], f"{policy_id}.{key}", integer=True)
        self.submitted = project.get("submitted_milestones", {})
        for key, row in self.submitted.items():
            if not isinstance(row, dict):
                raise ValueError(f"submitted_milestones.{key} needs date and optional source label")
            day(row.get("date"))
        self.as_of = day(project["as_of"])
        self.external_ifc = self.submitted_anchor("ifc", "target_ifc")
        self.construction_start = self.submitted_anchor("construction_start", "construction_start")
        if self.as_of is None or self.external_ifc is None:
            raise ValueError("as_of and target_ifc are required")
        self.buffered_ifc = self.external_ifc - timedelta(days=self.policy["ifc_buffer_days"])
        self.permits = unique_rows(project.get("permits", []), "permit")
        self.materials = unique_rows(project.get("materials", []), "material")
        self.tasks = unique_rows(project.get("tasks", []), "task")
        self.mapped = project.get("milestone_tasks", {})
        self.holidays = {day(value) for value in project.get("holidays", [])}
        self.pools = project.get("resources", {})
        if type(project.get("contracted_engineering", False)) is not bool:
            raise ValueError("contracted_engineering must be true or false")
        self.capacity = defaultdict(lambda: Decimal(0))
        self.plan = {}
        self.material_plan = {}
        self.window_conflicts = {}
        self.work_constraints = {}
        self.risks = []
        self._visiting = set()
        self._ordered = set()
        self.horizon = self.as_of + timedelta(weeks=260)
        self.classification = complexity(project, self.materials, self.permits)
        self.required = self.required_dates()

    def submitted_anchor(self, key, field):
        specified = day(self.project.get(field))
        submitted = day(self.submitted.get(key, {}).get("date"))
        if specified and submitted and specified != submitted:
            raise ValueError(f"{field} conflicts with submitted_milestones.{key}.date")
        return submitted or specified

    def risk(self, level, code, target, message, action, days=None, constraints=()):
        category = {"blocking": "entered_plan_miss", "review": "missing_confirmation",
                    "warning": "planning_warning"}[level]
        if code in {"internal_ifc_buffer", "order_buffer_missed", "policy_delivery_buffer",
                    "release_after_order_deadline", "paired_ifc_target_miss"}:
            category = "planning_buffer_miss"
        self.risks.append({"level": level, "code": code, "target": target,
                           "message": message, "action": action, "calendar_days": days,
                           "conflict_type": category, "controlling_constraints": list(constraints)})

    def required_dates(self):
        p, r = self.project, self.rules
        required = dict.fromkeys(MILESTONES)
        required["ifc"] = self.buffered_ifc
        classification = self.classification["class"]
        if classification:
            early, later = r["design_offsets"][classification]
            required["design30"] = self.buffered_ifc - timedelta(weeks=early)
            required["design60"] = self.buffered_ifc - timedelta(weeks=later)
            required["scoping_complete"] = required["design30"] - timedelta(weeks=r["scoping_before_design30_weeks"])
        else:
            self.risk("review", "complexity_unresolved", "design", "Required design dates lack a complexity class.",
                      "Confirm classification with engineering and record the reason.")
        for key, permit in self.permits.items():
            submit, ready = r["permit_ready_offsets"][permit["category"]]
            required[f"permit_submit:{key}"] = self.buffered_ifc - timedelta(weeks=submit)
            required[f"permit_ready:{key}"] = required[f"permit_submit:{key}"] - timedelta(weeks=ready)
        service = self.submitted_anchor("in_service", "target_in_service")
        if service:
            required["in_service"] = service
        required["construction_start"] = self.construction_start
        for key in ("kickoff", "engineering_start", "materials_ordered", "materials_delivered"):
            required[key] = None
        if unknown := self.submitted.keys() - required.keys():
            raise ValueError(f"Unknown submitted milestone: {', '.join(sorted(unknown))}")
        return required

    def workday(self, when):
        return when.weekday() < 5 and when not in self.holidays

    def work(self, key, task, start, window_end):
        constraints = self.work_constraints.setdefault(key, [])
        if window_end:
            constraints.append(f"entered work window ends {window_end}")
        pool_key = task.get("resource")
        if "hours" in task:
            pool = self.pools.get(pool_key) or {}
            if pool.get("hours_per_workday") is None:
                self.risk("review", "resource_capacity_missing", key,
                          f"Productive hours per workday are missing for {pool_key or 'the unassigned pool'}.",
                          "Assign the activity to a resource and enter its productive capacity.")
                return None, None
            daily = Decimal(str(number(pool["hours_per_workday"], pool_key)))
            if pool.get("contracted", False) and not self.project.get("contracted_engineering", False):
                raise ValueError(f"Task {key} uses contracted capacity while contracting is disabled")
            if pool.get("available_from"):
                available_from = day(pool["available_from"])
                if available_from >= start:
                    constraints.append(f"{pool_key} available from {available_from}")
                start = max(start, available_from)
            if pool.get("available_until"):
                window_end = min(day(pool["available_until"]), window_end or self.horizon)
                constraints.append(f"{pool_key} available until {pool['available_until']}")
            remaining = Decimal(str(number(task.get("remaining_hours", task["hours"]), key)))
            if remaining > Decimal(str(number(task["hours"], key))):
                raise ValueError(f"{key} remaining_hours exceeds total hours")
            if daily == 0 and remaining:
                self.risk("blocking", "no_resource_capacity", key, f"Resource pool {pool_key} has zero entered capacity.",
                          "Assign an available pool or update the staffing plan.", constraints=[pool_key])
                return None, None
            work_type = "hours"
        else:
            remaining = number(task.get("remaining_workdays", task["workdays"]), key, integer=True)
            if remaining > number(task["workdays"], key, integer=True):
                raise ValueError(f"{key} remaining_workdays exceeds total workdays")
            work_type = "workdays"
        limit = self.horizon
        reserved = {}
        first = None
        current = start
        while remaining > 0 and current <= limit:
            if self.workday(current):
                available = max(daily - self.capacity[pool_key, current], 0) if work_type == "hours" else 1
                if work_type == "hours" and available < daily and f"shared capacity: {pool_key}" not in constraints:
                    constraints.append(f"shared capacity: {pool_key}")
                used = min(remaining, available)
                if used:
                    first = first or current
                    remaining -= used
                    if work_type == "hours":
                        reserved[current] = used
            if remaining:
                current += DAY
        if remaining or start > limit:
            self.risk("blocking" if window_end and window_end <= limit else "review", "capacity_or_window", key,
                      "No finish found within the five-year calculation horizon.",
                      "Confirm capacity and dates, resequence the work, or secure another window.", constraints=constraints)
            return None, None
        if first is None:
            while current <= limit and not self.workday(current):
                current += DAY
            if current > limit:
                self.risk("blocking" if window_end else "review", "capacity_or_window", key,
                          "No working day is available inside the scheduling window.",
                          "Confirm the work calendar or secure another window.")
                return None, None
        if window_end and current > window_end:
            gap = (current - window_end).days
            self.window_conflicts[key] = {"window_end": window_end, "earliest_start": first or current,
                                          "earliest_finish_without_window": current, "gap_days": gap,
                                          "constraints": list(constraints)}
            self.risk("blocking", "capacity_or_window", key,
                      f"Work would finish {current}, {gap} calendar days beyond the {window_end} window, "
                      "assuming the same daily capacity continued.",
                      "Advance the controlling prerequisite, resequence work, or obtain a longer window.", gap, constraints)
            return None, None
        for when, used in reserved.items():
            self.capacity[pool_key, when] += used
        return first or current, current

    def material(self, key, dependencies):
        item, p, r = self.materials[key], self.project, self.rules
        site = day(item.get("need_by") or p.get("material_need_by"))
        need, need_basis = site, "entered site need-by"
        advance = self.policy["delivery_before_construction_days"]
        policy_delivery = None
        if advance is not None:
            if self.construction_start:
                policy_delivery = self.construction_start - timedelta(days=advance)
                if site is None or policy_delivery <= site:
                    need, need_basis = policy_delivery, f"proposed construction start minus {advance} calendar days"
            else:
                self.risk("review", "construction_anchor_missing", key,
                          "The meeting delivery target requires a proposed construction start.",
                          "Obtain the PM's proposed start and recalculate the delivery and order targets.")
                if need is None:
                    need_basis = "pending proposed construction start or site need-by"
        elif need is None:
            if self.construction_start:
                need, need_basis = self.construction_start, "construction start proxy"
            else:
                need = self.external_ifc + timedelta(weeks=r["default_need_after_external_ifc_weeks"])
                need_basis = "external IFC + 12 weeks"
            self.risk("review", "assumed_need_by", key, f"Material need-by uses {need_basis}.",
                      "Confirm the date the item must be at the site.")
        kind = item["kind"]
        policy = r["lead_weeks"].get(kind)
        supplied = item.get("supplier_lead_weeks")
        if supplied is not None:
            supplied = number(supplied, f"{key} supplier lead time", positive=True)
        effective = supplied if supplied is not None else policy
        if kind == "advanced_conductor":
            effective = max(effective, policy)
            if supplied is not None and supplied < policy:
                self.risk("review", "advanced_conductor_minimum", key,
                          "Supplier lead is below the v2 20-week planning minimum.",
                          "Confirm the lead-time basis and allow for standards review.")
        shipping_basis = item.get("shipping_basis", "unknown")
        if "lead_includes_shipping" in item:
            if type(item["lead_includes_shipping"]) is not bool:
                raise ValueError(f"{key} lead_includes_shipping must be true or false")
            explicit = "included" if item["lead_includes_shipping"] else "excluded"
            if shipping_basis not in {"unknown", explicit}:
                raise ValueError(f"{key} has conflicting shipping inputs")
            shipping_basis = explicit
        if shipping_basis not in {"included", "excluded", "unknown"}:
            raise ValueError(f"{key} shipping_basis must be included, excluded, or unknown")
        shipping = item.get("shipping_days")
        if shipping is not None:
            shipping = number(shipping, f"{key} shipping_days", integer=True)
            if shipping_basis != "excluded":
                raise ValueError(f"{key} separate shipping_days requires shipping_basis = excluded")
        if shipping_basis == "unknown" or (shipping_basis == "excluded" and shipping is None):
            self.risk("review", "shipping_unverified", key,
                      "Shipping coverage is unconfirmed; lead-only dates are conditional." if shipping_basis == "unknown"
                      else "The supplier excludes transit and transit duration is missing.",
                      "Confirm door-to-site coverage or enter the separate shipping days.")
        transit = shipping if shipping_basis == "excluded" else 0
        duration = math.ceil(effective * 7) + transit if effective is not None and transit is not None else None
        actual_order, planned_order = day(item.get("actual_order")), day(item.get("planned_order"))
        if actual_order and actual_order > self.as_of:
            raise ValueError(f"{key} has a future actual_order")
        blocked = any(entry["finish"] is None for entry in dependencies)
        anchors = [self.as_of] + [entry["finish"] for entry in dependencies if entry["finish"]]
        order = actual_order or (max(anchors + ([planned_order] if planned_order else []))
                                 if planned_order and not blocked else None)
        release_ready = max((entry["finish"] for entry in dependencies if entry["finish"]), default=None)
        order_drivers = []
        if planned_order and planned_order == order:
            order_drivers.append(f"planned order {planned_order}")
        if release_ready and release_ready == order:
            order_drivers.append(f"release by {item['release_task']} on {release_ready}")
        if planned_order and not actual_order and planned_order < self.as_of:
            self.risk("warning", "planned_order_elapsed", key, "The planned order date has passed.",
                      "Verify whether the order was placed or update the procurement plan.")
        entered_receipt = day(item.get("receipt_date"))
        receipt = entered_receipt
        if actual_order and receipt and receipt < actual_order:
            raise ValueError(f"{key} receipt precedes its actual order")
        delivery_confirmed = receipt is not None and item.get("receipt_confirmed") is True
        if order and receipt and order > receipt:
            self.risk("blocking", "order_after_receipt", key, "The order would occur after the entered receipt date.",
                      "Verify the order, release, and receipt dates with Supply Chain.", (order - receipt).days)
            delivery_confirmed = False
            receipt = None
        if not delivery_confirmed:
            calculated = order + timedelta(days=duration) if order and duration is not None else None
            receipt = max(date_value for date_value in (receipt, calculated) if date_value) if receipt or calculated else None
        if receipt is not None and receipt < self.as_of and item.get("received") is not True:
            self.risk("review", "receipt_elapsed", key, "The receipt date has passed without confirmed receipt.",
                      "Confirm actual delivery or obtain an updated delivery date.")
            receipt, delivery_confirmed = None, False
        if item.get("received") is True:
            if receipt is None or receipt > self.as_of or not delivery_confirmed:
                raise ValueError(f"{key} received status requires a confirmed receipt_date on or before as_of")
        elif blocked and not actual_order:
            receipt, delivery_confirmed = None, False
            self.risk("review", "material_release_undated", key,
                      "The engineering release required to order this item is undated.",
                      "Confirm release before relying on the supplier's delivery date.", constraints=[item["release_task"]])
        if not delivery_confirmed:
            self.risk("review", "material_unverified", key,
                      "Delivery date is provisional." if receipt else "Delivery date is unavailable.",
                      "Confirm procurement status and site delivery with the supplier.")
        buffer = timedelta(days=self.policy["procurement_buffer_days"])
        default_days = math.ceil(policy * 7) + transit if policy is not None and transit is not None else None
        policy_raw = need - timedelta(days=default_days) if need and default_days is not None else None
        supplier_raw = need - timedelta(days=duration) if need and duration is not None else None
        unbuffered = min((d for d in (policy_raw, supplier_raw) if d), default=None)
        policy_order_by = policy_raw - buffer if policy_raw else None
        supplier_order_by = supplier_raw - buffer if supplier_raw else None
        if policy is None:
            self.risk("review", "no_policy_lead", key, "The v2 source gives no lead time for this material key.",
                      "Confirm the applicable planning lead time and order rule.")
        applicable_deadline = unbuffered - buffer if unbuffered else None
        prior_workday = applicable_deadline
        while prior_workday and not self.workday(prior_workday):
            prior_workday -= DAY
        if prior_workday != applicable_deadline:
            self.risk("warning", "nonworking_order_deadline", key,
                      f"The calculated order deadline falls on a nonworking day; {prior_workday} is the prior workday.",
                      "Confirm the procurement calendar and release by the prior workday where applicable.")
        compare_date = order or (self.as_of if not actual_order else None)
        if applicable_deadline and compare_date and compare_date > applicable_deadline and item.get("received") is not True:
            self.risk("warning", "order_buffer_missed", key, "The order misses the buffered procurement date.",
                      "Confirm an earlier order, expedite delivery, or resequence downstream work.",
                      (compare_date - applicable_deadline).days, order_drivers)
        if not actual_order and release_ready and applicable_deadline and release_ready > applicable_deadline:
            self.risk("warning", "release_after_order_deadline", key,
                      f"Engineering releases this item {release_ready}, after the buffered action date {applicable_deadline}.",
                      "Review an earlier material release package with engineering and procurement.",
                      (release_ready - applicable_deadline).days, [item["release_task"]])
        physical_need = site or self.construction_start
        if advance is None:
            physical_need = physical_need or need
        if policy_delivery and receipt and receipt > policy_delivery:
            self.risk("warning", "policy_delivery_buffer", key, "Receipt misses the meeting's advance delivery target.",
                      "Ask Supply Chain whether earlier delivery or a documented exception is appropriate.",
                      (receipt - policy_delivery).days, order_drivers + [f"site delivery {receipt}"])
        if receipt and physical_need and receipt > physical_need:
            self.risk("blocking" if item.get("received") is not True else "warning", "delivery_miss", key,
                      f"Delivery {receipt} misses the applicable site or construction date {physical_need}.",
                      "Confirm expediting or a revised site sequence.", (receipt - physical_need).days,
                      order_drivers + [f"site delivery {receipt}"])
        order_status = "ordered" if actual_order else "planned" if planned_order else "pending"
        self.material_plan[key] = {
            "entered_site_need_by": site, "policy_delivery_target": policy_delivery,
            "shipping_basis": shipping_basis, "shipping_days": shipping, "supplier_confirmed": delivery_confirmed,
            "supplier_receipt_entered": entered_receipt, "supplier_lead_confirmed": item.get("supplier_lead_confirmed"),
            "buffered_order_by": applicable_deadline, "actual_order": actual_order, "order_status": order_status,
            "release_task": item.get("release_task"), "release_ready": release_ready, "ordering_constraints": order_drivers,
            "earliest_delivery_from_release": (max(release_ready, self.as_of) + timedelta(days=duration)
                                               if release_ready and duration is not None else None),
            "release_days_after_action": (release_ready - applicable_deadline).days
                                         if release_ready and applicable_deadline else None,
            "need_by": need, "need_basis": need_basis, "policy_lead_weeks": policy,
            "supplier_lead_weeks_entered": supplied, "effective_lead_weeks": effective,
            "unbuffered_order_by": unbuffered, "policy_order_by": policy_order_by,
            "with_entered_lead_order_by": supplier_order_by,
            "prior_workday_if_needed": prior_workday if prior_workday != applicable_deadline else None,
            "tsp_engineering_start_by": (applicable_deadline - timedelta(weeks=r["tsp_pre_po_weeks"])
                                         if kind == "tsp" and applicable_deadline else None),
            "planned_order": planned_order, "modeled_order": order, "forecast_receipt": receipt,
            "receipt_confirmed": delivery_confirmed, "received": item.get("received") is True,
        }
        return receipt, delivery_confirmed

    def dependencies(self, key):
        if key.startswith("delivery:"):
            item = self.materials[key.removeprefix("delivery:")]
            release = item.get("release_task")
            return [release] if release and not (item.get("actual_order") or item.get("received") is True) else []
        return self.tasks[key].get("depends_on", [])

    def order(self, key):
        if key in self._ordered:
            return
        if key in self._visiting:
            raise ValueError(f"Dependency cycle includes {key}")
        self._visiting.add(key)
        for dep in self.dependencies(key):
            self.order(dep)
        self._visiting.remove(key)
        self._ordered.add(key)
        self.schedule(key)

    def schedule(self, key):
        deps = self.dependencies(key)
        predecessors = [self.plan[dep] for dep in deps]
        confirmed = all(row["confirmed"] for row in predecessors)
        if key.startswith("delivery:"):
            finish, own_confirmed = self.material(key.removeprefix("delivery:"), predecessors)
            self.plan[key] = {"start": None, "finish": finish, "confirmed": own_confirmed and confirmed,
                              "actual": self.material_plan[key.removeprefix("delivery:")]["received"], "depends_on": deps}
            return
        task = self.tasks[key]
        actual = day(task.get("actual_finish"))
        actual_start = day(task.get("actual_start"))
        if actual_start and (actual_start > self.as_of or actual and actual_start > actual):
            raise ValueError(f"{key} has an invalid actual_start")
        if actual and actual > self.as_of:
            raise ValueError(f"{key} has a future actual_finish")
        kinds = [kind for kind in ("hours", "workdays", "gate") if kind in task]
        if not actual and len(kinds) != 1:
            raise ValueError(f"{key} must have exactly one of hours, workdays, or gate")
        if (("remaining_hours" in task and "hours" not in task)
                or ("remaining_workdays" in task and "workdays" not in task)):
            raise ValueError(f"{key} remaining work must use the same unit as its duration")
        unknown = [dep for dep in deps if self.plan[dep]["finish"] is None]
        latest = max((row["finish"] for row in predecessors if row["finish"] is not None), default=None)
        last_deps = [dep for dep in deps if latest is not None and self.plan[dep]["finish"] == latest]
        constraints = self.work_constraints.setdefault(key, [])
        if actual:
            start, finish, confirmed = actual_start, actual, True
        elif any(row["finish"] is None for row in predecessors):
            start, finish, confirmed = None, None, False
            constraints.extend(unknown)
            self.risk("review", "dependency_undated", key, f"These prerequisites have no finish: {', '.join(unknown)}.",
                      "Resolve the undated prerequisite before relying on this milestone.", constraints=unknown)
        elif "gate" in task:
            gate = task["gate"]
            finish = day(gate.get("date"))
            prior = max([self.as_of] + [row["finish"] for row in predecessors])
            start = None
            constraints.extend(last_deps if latest is not None and (finish is None or latest >= finish) else ["entered gate date"])
            if finish is not None and finish < prior:
                reason = (f"Prerequisites reach the gate on {prior}, after the entered date {finish}."
                          if latest and latest > finish else f"The entered gate date {finish} has passed without an actual record.")
                self.risk("blocking" if latest and latest > finish else "review", "gate_missed", key, reason,
                          "Confirm actual completion or book a new date.", (prior - finish).days, constraints)
                finish = None
            confirmed = confirmed and finish is not None and gate.get("confirmed") is True
            if not confirmed:
                self.risk("review", "unverified_gate", key, "The external gate lacks a confirmed date or prerequisite.",
                          "Confirm the gate with its owner and update the plan.")
        else:
            anchors = {"forecast date": self.as_of, **{dep: self.plan[dep]["finish"] + DAY for dep in deps}}
            if task.get("earliest_start"):
                anchors["entered earliest start"] = day(task["earliest_start"])
            earliest = max(anchors.values())
            constraints.extend(label for label, value in anchors.items() if value == earliest)
            if actual_start and not any(k in task for k in ("remaining_hours", "remaining_workdays")):
                start, finish, confirmed = actual_start, None, False
                self.risk("review", "progress_remaining_unknown", key,
                          "Work started but remaining effort or duration is missing.",
                          "Enter remaining hours or workdays as of the forecast date.")
            else:
                start, finish = self.work(key, task, earliest, day(task.get("window_end")))
                start = actual_start or start
            pool = self.pools.get(task.get("resource"), {})
            if pool.get("contracted", False) and pool.get("confirmed") is not True:
                self.risk("review", "contract_capacity_unconfirmed", key, "Vendor capacity is unconfirmed.",
                          "Confirm productive hours and availability with the vendor.")
                confirmed = False
            elif pool.get("confirmed") is False or (pool.get("role") == "crew" and pool.get("confirmed") is not True):
                self.risk("review", "resource_capacity_unconfirmed", key,
                          f"Availability of resource {task['resource']} is unconfirmed.",
                          "Confirm the staffing or crew calendar and rerun the forecast.", constraints=[task["resource"]])
                confirmed = False
        self.plan[key] = {"start": start, "finish": finish, "confirmed": confirmed and finish is not None,
                          "actual": actual is not None, "depends_on": deps,
                          "actual_start": actual_start, "actual_finish": actual,
                          "controlling_constraints": constraints,
                          "undated_prerequisites": unknown, "latest_dated_prerequisites": last_deps}

    def aggregate_material_milestone(self, milestone):
        ordered = milestone == "materials_ordered"
        field = "modeled_order" if ordered else "forecast_receipt"
        values = {key: row[field] for key, row in self.material_plan.items()}
        known = bool(values) and all(values.values())
        finish = max(values.values()) if known else None
        actual = known and all(row["actual_order"] if ordered else row["received"]
                               for row in self.material_plan.values())
        confirmed = actual if ordered else (known and all(
            self.plan[f"delivery:{key}"]["confirmed"] for key in values))
        return {"finish": finish, "actual": actual, "confirmed": confirmed,
                "controlling_constraints": [key for key, value in values.items() if value == finish]}

    def milestones(self):
        rows = {}
        for milestone, due in self.required.items():
            task_id = self.mapped.get(milestone)
            if milestone == "construction_start" and not task_id and "construction" in self.plan:
                task_id = "construction"
            task = self.plan[task_id] if task_id else {}
            if milestone in {"materials_ordered", "materials_delivered"} and not task_id:
                task = self.aggregate_material_milestone(milestone)
            original_task = self.tasks.get(task_id, {})
            single_event = "gate" in original_task or (
                bool(original_task.get("actual_finish")) and not any(k in original_task for k in ("hours", "workdays")))
            start_event = milestone in {"construction_start", "engineering_start", "kickoff"} and not single_event
            if start_event:
                observed = task.get("actual_start")
            else:
                observed = task.get("finish") if task.get("actual") else None
            finish = task.get("start" if start_event else "finish")
            finish = observed or finish
            constraints = task.get("controlling_constraints", [])
            submitted_row = self.submitted.get(milestone, {})
            submitted = day(submitted_row.get("date"))
            if milestone == "ifc":
                submitted = self.external_ifc
            elif milestone == "construction_start":
                submitted = self.construction_start
            elif milestone == "in_service" and not submitted:
                submitted = due
            gap = (finish - due).days if due and finish else None
            if due and due < self.as_of and not observed:
                self.risk("warning", "required_date_elapsed", milestone, "The required date has passed.",
                          "Verify actual completion or agree a recovery plan.", (self.as_of - due).days)
            if gap is not None and gap > 0:
                if milestone == "ifc":
                    self.risk("warning", "internal_ifc_buffer", milestone,
                              "Design reaches IFC after the internal planning deadline.",
                              "Recover the internal reserve or record the engineer's review.", gap, constraints)
                else:
                    self.risk("warning" if observed else "blocking", "milestone_miss", milestone,
                              f"The {'actual date' if observed else 'entered plan'} is {gap} calendar "
                              f"{'day' if gap == 1 else 'days'} beyond {due}.",
                              "Review the linked activity, prerequisites and resource availability.", gap, constraints)
            compared = finish
            if milestone == "ifc" and self.policy["id"] == "meeting_2026_11_13" and finish:
                compared = finish + timedelta(days=self.policy["ifc_buffer_days"])
            pm_gap = (compared - submitted).days if submitted and compared else None
            conditional = None
            conditional_gap = None
            if not finish and task_id in self.window_conflicts:
                window = self.window_conflicts[task_id]
                conditional = window["earliest_start" if start_event else "earliest_finish_without_window"]
                conditional_gap = (conditional - submitted).days if submitted else None
                if start_event and conditional_gap and conditional_gap > 0:
                    self.risk("blocking", "submitted_start_unattainable", milestone,
                              f"Even with a longer work window, the earliest start {conditional} misses the PM's {submitted} start.",
                              "Review the controlling delivery, crew or outage date with its owner.",
                              conditional_gap, constraints)
            if pm_gap and pm_gap > 0 and submitted != due and milestone != "ifc":
                self.risk("warning" if observed else "blocking", "submitted_milestone_miss", milestone,
                          f"The entered plan misses the submitted date {submitted}.",
                          "Review controlling prerequisites with the PM and record a recovery decision.", pm_gap, constraints)
            if finish is None and (due or submitted or task_id or milestone in MILESTONES):
                self.risk("review", "missing_forecast_date", milestone, "This milestone has no achievable date.",
                          "Connect it to an activity and resolve missing prerequisites or the limiting window.",
                          constraints=constraints)
            label = LABELS.get(milestone, milestone.replace("permit_ready:", "Permit package ready / ")
                               .replace("permit_submit:", "Permit submitted / "))
            rows[milestone] = {"label": label, "source_label": submitted_row.get("label"),
                               "submitted": submitted, "required": due, "forecast_or_actual": finish,
                               "forecast": finish if not observed else None, "actual_date": observed,
                               "days_after_required": gap, "days_after_submitted": pm_gap, "actual": bool(observed),
                               "conditional_date_without_window": conditional,
                               "conditional_days_after_submitted": conditional_gap,
                               "controlling_constraints": constraints,
                               "confirmed_dependencies": task.get("confirmed", False), "task": task_id}
        return rows

    def prerequisite(self, key, milestone):
        if not key or key not in self.plan:
            return False
        stack = [self.mapped.get(milestone)]
        seen = set()
        while stack:
            task = stack.pop()
            if task == key:
                return True
            if task in self.plan and task not in seen:
                seen.add(task)
                stack.extend(self.plan[task]["depends_on"])
        return False

    def coverage(self):
        for field in ("permits", "materials", "outage_required"):
            if field not in self.project or self.project[field] is None:
                self.risk("review", "scope_unknown", field, "This constraint has not been defined.",
                          "Enter confirmed scope or confirm that it does not apply.")
        if self.project.get("outage_required") is True:
            outage_tasks = [key for key, task in self.tasks.items() if task.get("role") == "outage"]
            if not outage_tasks or any(not self.prerequisite(key, "in_service") for key in outage_tasks):
                self.risk("review", "outage_missing", "outage", "Link the required outage work or gate to in-service.",
                          "Enter the approved outage date or window and link the affected activity.")
        construction_id = self.mapped.get("construction_start") or ("construction" if "construction" in self.tasks else None)
        if construction_id:
            linked = [construction_id]
            seen = set()
            while linked:
                key = linked.pop()
                if key not in seen:
                    seen.add(key)
                    linked.extend(self.plan[key]["depends_on"])
            has_crew = any(task.get("role") == "crew" and ("gate" in task or "actual_finish" in task)
                           or "hours" in task and self.pools.get(task.get("resource"), {}).get("role") == "crew"
                           for key in seen if (task := self.tasks.get(key)))
            if not has_crew:
                self.risk("review", "crew_availability_unverified", construction_id,
                          "The construction plan has no linked crew availability confirmation.",
                          "Link a crew availability gate or enter a crew resource with its availability and capacity.")
        for key, permit in self.permits.items():
            if permit["category"] == "sensitive_row" and "wetland_or_sensitive" not in permit:
                self.risk("review", "permit_complexity_unverified", key,
                          "The permit category groups wetland and sensitive work with other permit types.",
                          "Confirm whether this permit also triggers very-high complexity.")
            if not self.prerequisite(permit.get("approval_task"), permit.get("needed_for", "ifc")):
                self.risk("review", "permit_approval_not_linked", key, "Permit approval is absent from the schedule path it controls.",
                          "Link approval to the appropriate milestone and confirm the agency review date.")
        for key, item in self.materials.items():
            if "in_service" in self.required and not self.prerequisite(f"delivery:{key}", item.get("needed_for", "in_service")):
                self.risk("review", "delivery_not_linked", key, "This delivery is absent from the schedule path it controls.",
                          "Link delivery to the dependent milestone or activity.")
            if item["kind"] == "advanced_conductor" and not self.prerequisite(
                item.get("standards_review_task"), "ifc"
            ):
                self.risk("review", "advanced_standards_review", key,
                          "Advanced conductor introduces additional design and standards review.",
                          "Confirm the review scope and link the review activity to IFC.")
        for stakeholder in self.project.get("stakeholders", []):
            if stakeholder.get("affected_tasks"):
                continue
            if stakeholder.get("involved") and not self.prerequisite(stakeholder.get("review_task"), stakeholder.get("needed_for", "ifc")):
                self.risk("review", "stakeholder_review_missing", stakeholder["name"],
                          "A required stakeholder review is absent from its milestone path.",
                          "Assign an owner and add a review task with an agreed duration or date.")
        if self.project.get("contracted_engineering") and not any(
            self.pools.get(task.get("resource"), {}).get("contracted", False) for task in self.tasks.values()
        ):
            self.risk("review", "contract_capacity_missing", "contracted engineering",
                      "Contracted engineering is enabled without any work assigned to a vendor pool.",
                      "Enter vendor availability, assign work and add any mobilization or acceptance gates.")

    def run(self):
        for key in self.tasks:
            if key.startswith("delivery:"):
                raise ValueError("Task IDs starting with delivery: are reserved for material delivery")
        for key in [*self.tasks, *(f"delivery:{item}" for item in self.materials)]:
            self.order(key)
        if unknown := self.mapped.keys() - self.required.keys():
            raise ValueError(f"Unknown milestone keys: {', '.join(sorted(unknown))}")
        milestones = self.milestones()
        self.coverage()
        ifc = milestones["ifc"]
        ifc_finish = ifc["forecast_or_actual"]
        external_forecast = ifc_finish
        paired = self.policy["id"] == "meeting_2026_11_13"
        if paired and ifc_finish:
            external_forecast = ifc_finish + timedelta(days=self.policy["ifc_buffer_days"])
        if ifc_finish is not None and ifc_finish > self.external_ifc:
            self.risk("warning" if ifc["actual"] else "blocking", "external_ifc_miss", "ifc",
                      "IFC completion exceeds the external target.",
                      "Review recovery options and escalate the forecast miss.",
                      (ifc_finish - self.external_ifc).days, ifc["controlling_constraints"])
        elif paired and external_forecast and external_forecast > self.external_ifc:
            self.risk("warning", "paired_ifc_target_miss", "ifc",
                      f"Keeping the full provisional {self.policy['ifc_buffer_days']}-day separation "
                      "puts the paired external date past PM IFC.",
                      "Review the internal plan and confirm the intended external-date convention.",
                      (external_forecast - self.external_ifc).days, ifc["controlling_constraints"])
        ordered_risks = sorted(self.risks, key=lambda row: (
            {"blocking": 0, "review": 1, "warning": 2}[row["level"]], -(row["calendar_days"] or 0),
        ))
        levels = {row["level"] for row in ordered_risks}
        status = ("infeasible_as_entered" if "blocking" in levels
                  else "unverified" if "review" in levels
                  else "at_risk" if levels else "feasible_under_entered_assumptions")
        return {
            "project": self.project["name"], "as_of": self.as_of, "rules": self.rules["version"],
            "source_documents": self.rules["sources"], "input_assumptions": self.project.get("assumptions", []),
            "delivery_setup": {"stakeholders": self.project.get("stakeholders", []),
                               "contracted_engineering": self.project.get("contracted_engineering", False)},
            "complexity": self.classification, "engineering_hours": hours(self.project, self.rules),
            "supplied_benchmark_refs": self.project.get("benchmark_refs", []),
            "status": status, "external_ifc": self.external_ifc, "buffered_ifc": self.buffered_ifc,
            "policy": self.policy, "construction_start": self.construction_start,
            "external_ifc_forecast": external_forecast,
            "external_ifc_forecast_basis": (f"paired planning date: physical IFC completion plus "
                                            f"{self.policy['ifc_buffer_days']} calendar days"
                                            if paired else "physical IFC completion"),
            "external_ifc_days_after_target": (external_forecast - self.external_ifc).days if external_forecast else None,
            "physical_ifc_days_after_external_target": (ifc_finish - self.external_ifc).days if ifc_finish else None,
            "window_conflicts": self.window_conflicts,
            "milestones": milestones, "materials": self.material_plan, "activity_forecast": self.plan,
            "scheduled_hours_by_pool": {
                pool: float(sum(used for (key, _), used in self.capacity.items() if pool == key))
                for pool in self.pools
            },
            "risks": ordered_risks,
        }


class Forecast:
    """Public entry point for the schedule, engineering estimates and reviewable run."""
    def __init__(self, project, rules):
        self.project = project
        self.rules = rules

    def run(self):
        from engineering import engineering_details, prepare_project
        from review import new_record

        # Blank optional sections mean unknown. Keep the verbatim submission in the audit record.
        data = {key: value for key, value in self.project.items() if value is not None}
        working, metadata = prepare_project(data, self.rules)
        result = _ScheduleForecast(working, self.rules).run()
        details = engineering_details(data, result, metadata)
        if self.project.get("contracted_engineering") is None:
            result["delivery_setup"]["contracted_engineering"] = None
            details["contracting_review"].update(method="delivery mode pending", applicable=None)
            details["additional_risks"].append({
                "level": "review", "code": "delivery_mode_pending", "target": "contracted engineering",
                "message": "The internal or contracted delivery decision is unanswered.",
                "action": "Confirm the delivery mode and enter any acquisition and vendor constraints.",
                "calendar_days": None,
            })
        result["risks"].extend(details.pop("additional_risks", []))
        result.update(details)
        return new_record(self.project, self.rules, result)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--rules", type=Path, default=RULES_PATH)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--report", type=Path, help="Write a human-readable Markdown report")
    parser.add_argument("--revision", type=Path, action="append", default=[],
                        help="Apply an engineer review or edit in chronological order (repeatable)")
    args = parser.parse_args()
    try:
        from review import apply_revision
        project = load_json(args.project)
        rules = load_json(args.rules)
        def recalculate(working):
            return Forecast(working, rules).run()
        report = recalculate(project)
        for revision in args.revision:
            report = apply_revision(project, report, load_json(revision), recalculate)
        markdown = None
        if args.report:
            from report import render_report
            markdown = render_report(report)
            if args.output and args.report.resolve() == args.output.resolve():
                raise ValueError("Use different paths for the report and calculation record")
        destinations = [p.resolve() for p in [args.project, args.rules, *args.revision]]
        if any(p and p.resolve() in destinations for p in [args.report, args.output]):
            raise ValueError("Choose output paths distinct from the project, rules and revision files")
        output = json.dumps(report, indent=2, ensure_ascii=False, default=date.isoformat) + "\n"
        if args.output:
            args.output.write_text(output, encoding="utf-8")
        elif not args.report:
            print(output, end="")
        if markdown is not None:
            args.report.write_text(markdown, encoding="utf-8")
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError) as exc:
        parser.exit(2, f"Cannot calculate forecast: {exc}\n")


if __name__ == "__main__":
    main()
