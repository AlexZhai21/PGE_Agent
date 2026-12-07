"""Scripted contract fixtures. The supplied dates and verdicts are synthetic."""
from datetime import date

from ...contracts.group2 import (ConductorAssessment, EngineeringHours, Finding, Guardrails,
                                 MaterialCheck, RuleSnapshot, Schedule, Verdict)
from ..group2.pilot import with_basis


class DemoEngineeringProvider:
    demo = True
    version = "synthetic-group2-contract-1"

    def __init__(self, material_case="clear"):
        if material_case not in {"clear", "blocked", "missing_reservation"}:
            raise ValueError("Unknown demo material case.")
        self.material_case = material_case

    def _result(self, operation, request, data, units=None, **kwargs):
        return with_basis(operation, request, self.version, data, "Scripted synthetic handoff fixture.",
                          units or {}, status="available", demo=True, **kwargs)

    def initialize_rules(self, request):
        rules = RuleSnapshot(policy_id="demo-only", version="demo-1", source="scripted fixture",
                             scope="Synthetic contract example", calendar="Synthetic weekdays")
        return self._result("initialize_rules", request, rules, rule_version=rules.version)

    def check_material_feasibility(self, request):
        findings = []
        feasibility = "feasible"
        if self.material_case == "blocked":
            feasibility = "infeasible"
            findings.append(Finding(id="demo:late-delivery", rule_id="demo:site-need", severity="blocker",
                kind="infeasible", message="Synthetic supplier confirms the required delivery cannot be met.",
                affected_fields=["construction_start", "materials"], resolution_options=["Review construction start."]))
        elif self.material_case == "missing_reservation":
            feasibility = "unknown"
            findings.append(Finding(id="demo:reservation", rule_id="demo:site-need", severity="blocker",
                kind="missing_required", message="Verify whether the required material is reserved.",
                affected_fields=["materials"]))
        return self._result("check_material_feasibility", request, MaterialCheck(feasibility=feasibility, materials=[]),
                            findings=findings)

    def assess_conductor(self, request):
        return self._result("assess_conductor", request,
                            ConductorAssessment(applicable=False, screen="not_applicable"))

    def calculate_hours(self, request):
        # Fixed fixture values deliberately have no engineering authority.
        data = EngineeringHours(affected_locations=2, rate_per_location=10, baseline=20, expected=20,
                                labor_scope="synthetic design")
        return self._result("calculate_hours", request, data, {"affected_locations": "locations",
                            "rate_per_location": "hours/location", "baseline": "hours", "expected": "hours"})

    def calculate_guardrails(self, request):
        return self._result("calculate_guardrails", request, Guardrails(deadlines=[]))

    def calculate_schedule(self, request):
        data = Schedule(kickoff=date(2027, 1, 4), tasks=[], milestones={"demo-review": date(2027, 1, 8)},
                        order_prerequisite="feasible")
        return self._result("calculate_schedule", request, data)

    def validate_forecast(self, request):
        return self._result("validate_forecast", request, Verdict(feasibility=request.materials.data.feasibility),
                            findings=request.materials.findings)
