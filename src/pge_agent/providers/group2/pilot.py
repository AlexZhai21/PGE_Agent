"""Adapter for the supported December functions. No standalone scheduling policies."""
from group2_forecasting import pilot

from ...contracts.group2 import (Deadline, EngineeringHours, Finding, Guardrails, MaterialCheck,
                                 MaterialTiming, RuleSnapshot)
from ...models import Calculation
from ...pilot import supports_line
from .client import quantities, result_for


def with_basis(operation, request, version, data, basis, units, **metadata):
    calculations = []
    refs = {}
    for path, value in quantities(data.model_dump()):
        key = path.split(".")[0]
        unit = "date" if isinstance(value, str) else units.get(key)
        if unit is None:
            raise ValueError(f"Missing units for {operation}.{path}")
        calc_id = f"group2:{operation}:{path}"
        calculations.append(Calculation(calculation_id=calc_id, description=basis, value=value, unit=unit))
        refs[path] = calc_id
    return result_for(operation, request, version, data=data, numeric_refs=refs, calculations=calculations, **metadata)


def snapshot():
    rates = pilot.location_rates()
    return RuleSnapshot(policy_id="december-tline-pilot", version=pilot.POLICY,
        source="group2_forecasting.pilot and its versioned rules.json", scope="Transmission-line pilot",
        rates_per_location={key: rates[key] for key in ("provisional", "transmission", "distribution", "distribution_fiber")},
        design_offsets_weeks={key: pilot.RULES["design_offsets"][key] for key in ("standard", "high")},
        design_anchor="confirmed construction start", internal_reserve_days=pilot.TARGET_BUFFER.days,
        material_advance_days=pilot.MATERIAL_ADVANCE.days,
        unresolved=["Supplier availability and reservations", "Very-high complexity and IFC reserve",
                    "Conductor evaluation", "Capacity schedule and final feasibility"])


class DecemberPilot:
    version = "december-segmented-1"

    def initialize_rules(self, request):
        if not supports_line(request.project):
            return result_for("initialize_rules", request, self.version, status="unavailable",
                              limitations=["A supported transmission-line project type is required."])
        data = snapshot()
        return with_basis("initialize_rules", request, self.version, data, data.source,
                          {"rates_per_location": "hours/location", "design_offsets_weeks": "weeks",
                           "internal_reserve_days": "days", "material_advance_days": "days"},
                          status="available", rule_version=data.version)

    def _check_policy(self, request):
        if not supports_line(request.project) or request.rules.data != snapshot():
            raise ValueError("The December adapter requires the supported project and its own policy snapshot.")

    def calculate_hours(self, request):
        self._check_policy(request)
        project = request.project
        if not project.affected_locations:
            return result_for("calculate_hours", request, self.version, status="partial",
                limitations=["Confirm a positive affected count or review project applicability."],
                findings=[Finding(id="affected-count", rule_id="location-hours", kind="missing_required",
                                  severity="blocker", message="Confirm the affected location count.",
                                  affected_fields=["affected_locations"])])
        interface = project.interface if project.interface_confirmed else None
        total, rate = pilot.location_estimate(project.affected_locations, interface)
        data = EngineeringHours(affected_locations=project.affected_locations, rate_per_location=rate,
                                baseline=total, expected=total, labor_scope="December pilot engineering estimate")
        return with_basis("calculate_hours", request, self.version, data,
            f"{project.affected_locations} affected locations at {rate:g} hours/location ({interface or 'provisional'}).",
            {"affected_locations": "locations", "rate_per_location": "hours/location", "baseline": "hours",
             "expected": "hours"}, status="available")

    def calculate_guardrails(self, request):
        self._check_policy(request)
        project = request.project
        start = project.confirmed_start
        deadlines = pilot.design_deadlines(start, project.complexity) if start and start == project.construction_start else {}
        rows = [Deadline(milestone_id=name, requested=project.proposed_milestones.get(name), latest=latest,
                         internal_target=latest - pilot.TARGET_BUFFER, anchor="confirmed construction start",
                         rule_id="december-design-offset") for name, latest in deadlines.items()]
        if project.target_ifc:
            rows.append(Deadline(milestone_id="External Target IFC", requested=project.target_ifc,
                                 anchor="supplied IFC commitment", rule_id="requested-date"))
        limits = ["The pilot covers design offsets only. Permit and contracting dependencies are unresolved."]
        if not deadlines:
            limits.append("Confirm the construction date and a supported standard or high complexity.")
        return with_basis("calculate_guardrails", request, self.version, Guardrails(deadlines=rows),
                          "Requested commitments and December design offsets with internal reserve.", {},
                          status="partial", limitations=limits)

    def check_material_feasibility(self, request):
        self._check_policy(request)
        project = request.project
        start = project.confirmed_start
        rows, findings = [], []
        for index, item in enumerate(project.materials):
            material_id = item.material_id or f"legacy-material-{index + 1}"
            need, order, receipt = (None, None, None)
            if start and start == project.construction_start:
                need, order, receipt = pilot.material_timing(start, item)
            rows.append(MaterialTiming(material_id=material_id, name=item.name, supplier=item.supplier,
                lead_weeks=item.lead_weeks, lead_source=item.lead_source, lead_as_of=item.lead_as_of,
                planned_order=item.planned_order, actual_order=item.actual_order, reserved=item.reserved,
                in_stock=item.in_stock, confirmed_delivery=item.confirmed_delivery, need_by=need,
                latest_order=order, estimated_delivery=receipt))
            if receipt and need and receipt > need:
                findings.append(Finding(id=f"late-plan:{material_id}", rule_id="december-material-timing",
                    kind="guideline", severity="warning", message="The planned order projects a late delivery.",
                    expected=str(need), observed=str(receipt), affected_material_ids=[material_id],
                    affected_fields=["materials"], resolution_options=["Verify order, stock, reservation and delivery."]))
        return with_basis("check_material_feasibility", request, self.version,
            MaterialCheck(feasibility="unknown", materials=rows),
            "Reviewed material inputs; December site target and supplier lead applied to planned order.",
            {"materials": "weeks"}, status="partial", findings=findings,
            limitations=["Timing only. The pilot cannot verify physical feasibility or supplier commitments."])
