"""Adapter for the segmented engineering requests."""
from group2_forecasting import pilot

from ...contracts.group2 import (Deadline, EngineeringEvidence, EngineeringHours, Finding, Guardrails,
                                 MaterialCheck, MaterialTiming, RuleSnapshot, digest)
from ...models import Calculation
from ...pilot import supports_line
from . import conductors, material_hours, permitting, schedule_validation, scheduling
from .client import quantities, result_for


def calculation_id(operation, path):
    return f"group2:{operation}:{path}"


def policy_evidence(operation, rule):
    return EngineeringEvidence(evidence_id=f"group2:{operation}:{rule['id']}", origin="policy",
                               source_ref=rule["source"],
                               original_text=f"{pilot.REGISTER['status'].capitalize()}. {rule['basis']}")


def with_basis(operation, request, version, data, basis, units, *, evidence=(), **metadata):
    calculations = []
    refs = {}
    evidence_ids = [item.evidence_id for item in evidence]
    for path, value in quantities(data.model_dump()):
        key = path.split(".")[0]
        unit = "date" if isinstance(value, str) else units.get(path, units.get(key))
        if unit is None:
            raise ValueError(f"Missing units for {operation}.{path}")
        calc_id = calculation_id(operation, path)
        calculations.append(Calculation(calculation_id=calc_id, description=basis, value=value, unit=unit,
                                        evidence_ids=evidence_ids))
        refs[path] = calc_id
    return result_for(operation, request, version, data=data, numeric_refs=refs, calculations=calculations,
                      evidence=list(evidence), **metadata)


def snapshot():
    return RuleSnapshot(policy_id=pilot.REGISTER["policy_id"], version=pilot.POLICY,
        source="group2_forecasting.pilot and its versioned rules.json", scope=pilot.REGISTER["scope"],
        rates_per_location=pilot.location_rates(), design_offsets_weeks=pilot.DESIGN_RULE["offsets_weeks"],
        design_anchor=pilot.START_RULE["anchor"], internal_reserve_days=pilot.TARGET_BUFFER.days,
        material_advance_days=pilot.MATERIAL_ADVANCE.days, unresolved=pilot.REGISTER["unresolved"])


MATERIAL_OPERATION = "check_material_feasibility"
REVIEW_VERSION_SUFFIX = "+review."
WORK_TYPE = {"provisional": "provisional", "transmission": "transmission only",
             "distribution": "transmission and distribution",
             "distribution_fiber": "transmission, distribution, and fiber"}


def schedule_demo(request):
    return any(result is not None and result.demo for result in (
        request.rules, request.hours, request.guardrails, request.materials, request.conductor,
    ))


def reviewed_evidence(operation, reviewed):
    if reviewed is None:
        return []
    return [EngineeringEvidence(evidence_id=f"group2:{operation}:reviewed-inputs", origin="engineering_record",
                                source_ref=reviewed.source_ref,
                                original_text="Group 2 engineering inputs reviewed for these project inputs and forecast date.")]


def material_timing(item, material_id, start):
    confirmed = item.confirmed_delivery
    need, latest_order, estimate, earliest = (None, None, None, None)
    if start is not None:
        need, latest_order, estimate = pilot.material_timing(start, item, actual_order=item.actual_order)
        # Moving construction cannot resolve an independently entered site deadline.
        if confirmed and (item.need_by is None or confirmed <= item.need_by):
            earliest = confirmed + pilot.MATERIAL_ADVANCE
    return MaterialTiming(material_id=material_id, name=item.name, supplier=item.supplier,
        lead_weeks=item.lead_weeks, lead_source=item.lead_source, lead_as_of=item.lead_as_of,
        planned_order=item.planned_order, actual_order=item.actual_order, reserved=item.reserved,
        in_stock=item.in_stock, confirmed_delivery=confirmed, need_by=need, latest_order=latest_order,
        estimated_delivery=estimate, earliest_construction=earliest)


def material_finding(row, index, evidence_id, start, independent_need):
    material_id = row.material_id
    field = f"materials.{material_id}"
    fields = [f"{field}.confirmed_delivery"]
    options = ["Confirm whether the required quantity can be delivered to site earlier."]
    details = dict(rule_id=pilot.MATERIAL_RULE["id"], affected_material_ids=[material_id],
                   affected_milestones=["Construction start"], evidence_ids=[evidence_id])
    if row.confirmed_delivery is not None:
        if row.confirmed_delivery <= row.need_by:
            return None
        late_days = (row.confirmed_delivery - row.need_by).days
        day_unit = "day" if late_days == 1 else "days"
        paths = ["need_by", "confirmed_delivery"]
        impact = "Resolve the independent site delivery deadline to establish construction readiness."
        if row.earliest_construction is not None:
            fields.append("construction_start")
            paths.append("earliest_construction")
            start_delay = (row.earliest_construction - start).days
            impact = (f"For this item, the earliest construction start is {row.earliest_construction}, "
                      f"{start_delay} calendar {day_unit} after the confirmed start.")
            options.append(f"Review a construction start on or after {row.earliest_construction} for this item.")
        else:
            options.append("Review the independent site deadline with the project team.")
        return Finding(id=f"late-confirmed:{material_id}", kind="infeasible", severity="blocker",
            message=f"{row.name} has a confirmed site delivery {late_days} calendar {day_unit} after the required date. {impact}",
            expected=row.need_by.isoformat(), observed=row.confirmed_delivery.isoformat(), affected_fields=fields,
            resolution_options=options, calculation_ids=[calculation_id(MATERIAL_OPERATION, f"materials.{index}.{path}")
                                                        for path in paths], **details)
    if row.estimated_delivery and row.estimated_delivery > row.need_by:
        late_days = (row.estimated_delivery - row.need_by).days
        day_unit = "day" if late_days == 1 else "days"
        impact = "The projected receipt misses an independent site deadline for this item."
        if independent_need is None or row.estimated_delivery <= independent_need:
            projected_start = row.estimated_delivery + pilot.MATERIAL_ADVANCE
            impact = f"If this receipt holds, this item supports construction from {projected_start} at the earliest."
        return Finding(id=f"late-plan:{material_id}", kind="guideline", severity="warning",
            message=f"Projected delivery for {row.name} is {late_days} calendar {day_unit} after the required site date. {impact}",
            expected=row.need_by.isoformat(), observed=row.estimated_delivery.isoformat(), affected_fields=fields,
            resolution_options=[f"Ask Supply Chain to verify the order and secure delivery by {row.need_by}.",
                                "Review the construction start if the supplier confirms the late date."],
            calculation_ids=[calculation_id(MATERIAL_OPERATION, f"materials.{index}.{path}")
                             for path in ("need_by", "estimated_delivery")], **details)
    if row.reserved is None:
        fields.append(f"{field}.reserved")
    return Finding(id=f"confirm-site-delivery:{material_id}", kind="data_uncertainty", severity="warning",
        message=f"Confirm site delivery for the required quantity of {row.name}.", affected_fields=fields,
        resolution_options=["Verify delivery with the supplier or confirm the available stock or reservation and its site date."],
        **details)


class DecemberPilot:
    version = "segmented-engineering-1"

    def __init__(self, reviewed_inputs=()):
        self._reviews = {}
        for record in reviewed_inputs:
            key = (record.input_fingerprint, record.as_of)
            if key in self._reviews:
                raise ValueError("Supply one reviewed engineering input record per project fingerprint and forecast date.")
            self._reviews[key] = record.model_copy(deep=True)

    def _review_for(self, request):
        return self._reviews.get((request.project.input_identity(), request.as_of))

    def _version_for(self, reviewed):
        # The rule envelope participates in the downstream request digest.
        return self.version if reviewed is None else self.version + REVIEW_VERSION_SUFFIX + digest(reviewed)

    def initialize_rules(self, request):
        if not supports_line(request.project):
            return result_for("initialize_rules", request, self.version, status="unavailable",
                              limitations=["A supported transmission-line project type is required."])
        data = snapshot()
        operation = "initialize_rules"
        reviewed = self._review_for(request)
        evidence = [policy_evidence(operation, rule) for rule in pilot.REGISTER["rules"].values()]
        evidence.extend(reviewed_evidence(operation, reviewed))
        return with_basis(operation, request, self._version_for(reviewed), data, data.source,
                          {"rates_per_location": "hours/location", "design_offsets_weeks": "weeks",
                           "internal_reserve_days": "days", "material_advance_days": "days"},
                          evidence=evidence, limitations=pilot.REGISTER["limitations"],
                          status="available", rule_version=data.version, demo=bool(reviewed and reviewed.demo))

    def _check_policy(self, request):
        if not supports_line(request.project) or request.rules.data != snapshot():
            raise ValueError("The provider requires a supported project and its own policy snapshot.")
        reviewed = self._review_for(request)
        version = self._version_for(reviewed)
        initialized = request.rules.provider_version
        if (reviewed is not None or REVIEW_VERSION_SUFFIX in initialized) and initialized != version:
            raise ValueError("Initialize rules with the current Group 2 reviewed input record before recalculating.")
        return reviewed, version

    def assess_conductor(self, request):
        reviewed, version = self._check_policy(request)
        operation = "assess_conductor"
        review = reviewed.conductor if reviewed else conductors.NO_REVIEW
        evaluation = conductors.assess(request.project, review)
        data = evaluation.data
        limitations = [*data.missing_inputs]
        findings = []
        if evaluation.selection_issue:
            limitations.append(evaluation.selection_issue)
            findings.append(Finding(id="conductor-selection", rule_id="conductor-workbook-screen", kind="invalid_proposal",
                severity="warning", message=evaluation.selection_issue,
                affected_fields=["conductor.selected_candidate_id", "conductor.screening_answers"],
                resolution_options=["Review the screening and confirm an eligible conductor in the engineer review form."]))
        if data.applicable and data.candidates and all(row.eligible is False for row in data.candidates):
            findings.append(Finding(id="conductor-ampacity", rule_id="conductor-workbook-ampacity", kind="infeasible",
                severity="blocker", message="The listed conductors fall below the required seasonal ampacity.",
                affected_fields=["conductor.required_ampacity", "conductor.candidates"],
                resolution_options=["Verify the required rating and submit a candidate that can meet it."]))
        units = {"score": "points"}
        for index, _ in enumerate(data.candidates):
            for field, unit in (("seasonal_ampacity", "A"), ("total_cost", "USD"), ("normalized_cost", "USD millions/mile/kA")):
                units[f"candidates.{index}.{field}"] = unit
        evidence = [EngineeringEvidence(evidence_id=f"group2:{operation}:{key}", origin="engineering_record",
            source_ref=source, original_text=basis) for key, source, basis in (
                ("screen", conductors.REFERENCE["source"], "Apply the reviewed weighted screening criteria."),
                ("cost", conductors.REFERENCE["source"], "Compare overall project cost per mile and kiloamp among qualifying alternatives."),
                ("reference", conductors.REFERENCE["source"], "Reference ratings and unit costs for the comparison."),
            )]
        evidence.extend(reviewed_evidence(operation, reviewed))
        return with_basis(operation, request, version, data,
            "Reviewed scope and seasonal requirement using the configured screening criteria, rated capacity and cost formulas.",
            units, evidence=evidence, status="partial" if limitations else "available",
            findings=findings, limitations=limitations, demo=request.rules.demo)

    def calculate_hours(self, request):
        reviewed, version = self._check_policy(request)
        operation = "calculate_hours"
        project = request.project
        if not project.affected_locations:
            return result_for(operation, request, version, status="partial", demo=request.rules.demo,
                limitations=["Confirm a positive affected count or review project applicability."],
                findings=[Finding(id="affected-count", rule_id="location-hours", kind="missing_required",
                                  severity="blocker", message="Confirm the affected location count.",
                                  affected_fields=["affected_locations"])])
        interface = project.interface if project.interface_confirmed else None
        review = reviewed.conductor if reviewed else conductors.NO_REVIEW
        conductor = conductors.assess(project, review)
        active_materials, _ = conductors.active_materials(project, conductor, review)
        scope = reviewed.material_hours if reviewed else None
        adjustments, findings = material_hours.reviewed_adjustments(project, active_materials, scope)
        selected_scope, limitation = conductors.reviewed_hour_scope(conductor, project, review)
        if selected_scope is not None:
            adjustments[conductors.HOURS_ADDER] = selected_scope
        if limitation:
            findings.append(material_hours.open_input(conductors.HOURS_ADDER, "conductor.candidates", limitation))

        count = project.affected_locations
        estimate = pilot.engineering_estimate(count, interface, adjustments)
        rate = request.rules.data.rates_per_location[estimate["rate_key"]]
        baseline = estimate["base_hours"]
        basis = [f"{count} affected locations × {rate:g} hours per location "
                 f"= {baseline:g} base hours at the {WORK_TYPE[estimate['rate_key']]} rate."]
        adders = {}
        for row in estimate["adders"]:
            kind, locations, extra_rate = row["kind"], row["structures"], row["expected_rate"]
            name = material_hours.MATERIAL_NAMES[kind]
            adders[kind] = locations * (extra_rate or 0)
            if locations:
                basis.append(f"Allow {adders[kind]:g} additional hours for {name} across {locations} locations "
                             f"at {extra_rate:g} hours per location.")
        bounds = ({"low": estimate["low"], "high": estimate["high"]}
                  if not findings and estimate["low"] != estimate["high"] else {})
        data = EngineeringHours(affected_locations=count, rate_per_location=rate, baseline=baseline,
                                expected=estimate["expected"], adders=adders,
                                phase_hours=reviewed.phase_hours if reviewed else {},
                                labor_scope="Segmented engineering estimate", **bounds)
        evidence = [policy_evidence(operation, pilot.HOURS_RULE)]
        evidence.extend(reviewed_evidence(operation, reviewed))
        if adjustments or findings:
            evidence.append(EngineeringEvidence(evidence_id=material_hours.EVIDENCE_ID, origin="policy",
                source_ref=pilot.MATERIAL_HOURS_SOURCE,
                original_text="Apply the documented allowances to reviewed FRP, specialty steel and advanced conductor locations."))
        if findings:
            basis.append("This subtotal includes the reviewed scope to date. Complete the open material inputs.")
        return with_basis(operation, request, version, data, " ".join(basis),
            {"affected_locations": "locations", "rate_per_location": "hours/location", "baseline": "hours",
             "expected": "hours", "adders": "hours", "low": "hours", "high": "hours",
             "phase_hours": "hours"}, evidence=evidence, demo=request.rules.demo,
             status="partial" if findings else "available", limitations=[f.message for f in findings], findings=findings)

    def calculate_guardrails(self, request):
        reviewed, version = self._check_policy(request)
        operation = "calculate_guardrails"
        project = request.project
        start = project.confirmed_start
        deadlines = pilot.design_deadlines(start, project.complexity) if start and start == project.construction_start else {}
        rows = [Deadline(milestone_id=name, requested=project.proposed_milestones.get(name), latest=latest,
                         internal_target=latest - pilot.TARGET_BUFFER, anchor=pilot.START_RULE["anchor"],
                         rule_id=pilot.DESIGN_RULE["id"]) for name, latest in deadlines.items()]
        if project.target_ifc:
            rows.append(Deadline(milestone_id="External Target IFC", requested=project.target_ifc,
                                 anchor="supplied IFC commitment", rule_id="requested-date"))
        limits = []
        if not deadlines:
            limits.append("Confirm the construction date and a supported standard or high complexity.")
        if not project.target_ifc:
            limits.append("Confirm the external IFC commitment.")
        requirements = reviewed.permit_requirements if reviewed else ()
        if not requirements and (project.permitting or "").strip().casefold() not in {
                "none", "no permit", "no permits", "not required"}:
            limits.append("Confirm permit requirements and any controlling deadlines.")
        if project.outage_required is not False:
            limits.append("Confirm outage applicability and any required clearance window.")
        if project.contracted_engineering is not False:
            limits.append("Confirm contracting applicability and any required vendor acquisition activities.")
        review = reviewed.conductor if reviewed else conductors.NO_REVIEW
        conductor = conductors.assess(project, review)
        prerequisites = {}
        if conductor.selected_advanced:
            prerequisites = {conductors.REVIEW_TASK: ["design_60"], "final_review": [conductors.REVIEW_TASK],
                             "ifc": ["final_review"]}
        permits = {permit.name: due for permit in requirements
                   if (due := permitting.required_date(project, permit)) is not None}
        data = Guardrails(deadlines=rows, prerequisites=prerequisites, permitting_deadlines=permits)
        return with_basis(operation, request, version, data,
                          "Reviewed commitments, configured design offsets with internal reserve, and permit deadlines.", {},
                          status="partial" if limits else "available", limitations=limits,
                          evidence=reviewed_evidence(operation, reviewed), demo=request.rules.demo)

    def calculate_schedule(self, request):
        reviewed, version = self._check_policy(request)
        operation = "calculate_schedule"
        result = scheduling.calculate(request, reviewed.permit_requirements if reviewed else ())
        return with_basis(operation, request, version, result.data, scheduling.SCHEDULE_BASIS,
            {"tasks": "workdays", "phase_hours": "hours", "capacity_hours_per_week": "hours/week"},
            status=result.status, findings=result.findings, demo=schedule_demo(request),
            evidence=reviewed_evidence(operation, reviewed),
            limitations=[finding.message for finding in result.findings])

    def validate_forecast(self, request):
        reviewed, version = self._check_policy(request)
        operation = "validate_forecast"
        evidence = {key: policy_evidence(operation, rule) for key, rule in (
            ("start", pilot.START_RULE), ("design", pilot.DESIGN_RULE), ("materials", pilot.MATERIAL_RULE),
        )}
        requirements = reviewed.permit_requirements if reviewed else ()
        if requirements:
            evidence["permits"] = EngineeringEvidence(evidence_id=f"group2:{operation}:permit-inputs",
                origin="engineering_record", source_ref=reviewed.source_ref,
                original_text="Compare the approved or projected permit date with the linked milestone and any earlier requirement.")
        result = schedule_validation.validate(request, scheduling.calculate(request, requirements),
                                              {key: item.evidence_id for key, item in evidence.items()}, requirements)
        return result_for(operation, request, version, demo=schedule_demo(request) or request.schedule.demo,
                          evidence=list(evidence.values()), **result)

    def check_material_feasibility(self, request):
        reviewed, version = self._check_policy(request)
        project = request.project
        start = project.confirmed_start if project.confirmed_start == project.construction_start else None
        review = reviewed.conductor if reviewed else conductors.NO_REVIEW
        active, link_issue = conductors.active_materials(project, conductors.assess(project, review), review)
        rows = [material_timing(item, item.material_id or f"legacy-material-{index + 1}", start) for index, item in active]
        start_evidence = policy_evidence(MATERIAL_OPERATION, pilot.START_RULE)
        material_evidence = policy_evidence(MATERIAL_OPERATION, pilot.MATERIAL_RULE)
        findings, limitations = [], []
        if link_issue:
            limitations.append(link_issue)
            findings.append(Finding(id="conductor-material-link", rule_id=pilot.MATERIAL_RULE["id"],
                kind="data_uncertainty", severity="warning", message=link_issue,
                affected_fields=["materials", "conductor.candidates"],
                resolution_options=["Confirm the chosen conductor and its option-specific supplier record."]))
        if start is None:
            limitations.append("The site delivery deadline requires a confirmed construction start.")
            findings.append(Finding(id="unconfirmed-construction-start", rule_id=pilot.START_RULE["id"],
                kind="missing_required", severity="blocker", message=limitations[-1],
                affected_fields=["construction_start"], evidence_ids=[start_evidence.evidence_id],
                resolution_options=["Confirm the construction start against the project manager's schedule."]))
        else:
            for index, (row, (_, item)) in enumerate(zip(rows, active)):
                finding = material_finding(row, index, material_evidence.evidence_id, start, item.need_by)
                if finding is not None:
                    findings.append(finding)
        if not rows:
            limitations.append("Provide the reviewed material scope to establish material feasibility.")
        elif any(row.confirmed_delivery is None for row in rows):
            limitations.append("Confirm site delivery and the required quantity for each unverified material.")
        if any(finding.kind == "infeasible" for finding in findings):
            feasibility = "infeasible"
        else:
            feasibility = "unknown" if limitations else "feasible"
        evidence = [start_evidence, material_evidence, *reviewed_evidence(MATERIAL_OPERATION, reviewed)]
        return with_basis(MATERIAL_OPERATION, request, version,
            MaterialCheck(feasibility=feasibility, materials=rows),
            "Site due date uses the confirmed construction start less 30 weeks or an earlier entered need. "
            "Latest order subtracts entered lead weeks to site. Estimates use the recorded or planned order date. "
            "A confirmed site delivery can establish a construction date for the item using the same 30-week interval.",
            {"materials": "weeks"}, evidence=evidence, demo=request.rules.demo,
            status="partial" if limitations else "available", findings=findings, limitations=limitations)
