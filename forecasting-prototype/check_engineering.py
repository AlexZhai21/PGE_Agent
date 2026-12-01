"""Engineering integration checks. Run with python3 check_engineering.py."""

from copy import deepcopy
from datetime import date, timedelta
from pathlib import Path
import unittest

from engineering import DEPARTMENTS
from forecast import Forecast, RULES_PATH, load_json


class EngineeringChecks(unittest.TestCase):
    def setUp(self):
        self.rules = load_json(RULES_PATH)
        self.project = {
            "name": "Engineering integration check", "as_of": "2026-11-19", "target_ifc": "2027-09-30",
            "policy": "meeting_2026_11_13", "interface": "distribution",
            "engineering_hours": {"structures": 42, "material_adders": {"frp": {"structures": 42}},
                                  "task_quantities": {"existing_poles": 42, "replacement_poles": 42,
                                                      "estimate_qc_poles": 42, "sketches_to_draft": 42,
                                                      "sheets_to_check": 42}},
            "permits": [], "materials": [], "outage_required": False, "contracted_engineering": False,
            "benchmark_characteristics": {"project_type": "Pole Replacement", "voltage_kv": 115,
                                          "line_miles": 3.1, "terrain": "Rural-flat", "fire_tier": "Tier 2"},
            "resources": {"design": {"hours_per_workday": 8}, "checking": {"hours_per_workday": 4}},
            "tasks": [{"id": "model", "hours": 8, "resource": "design"},
                      {"id": "check", "hours": 4, "resource": "checking", "depends_on": ["model"]},
                      {"id": "other", "workdays": 1}],
            "milestone_tasks": {"ifc": "check"},
            "stakeholders": [{"name": name, "involved": False} for name in DEPARTMENTS],
        }

    def run_project(self):
        return Forecast(self.project, self.rules).run()

    def contract(self, **values):
        self.project["contracted_engineering"] = True
        self.project["contract"] = values
        self.project["resources"]["vendor"] = {"hours_per_workday": 4, "available_from": "2026-11-19",
                                              "contracted": True, "confirmed": False}
        self.project["tasks"][0]["resource"] = "vendor"

    def test_fiber_recalculates_only_linked_work_and_preserves_input(self):
        baseline = self.run_project()
        row = next(s for s in self.project["stakeholders"] if s["name"] == "Fiber engineering")
        row.update(involved=True, labor_hours=8, resource="checking", depends_on=["model"],
                   affected_tasks=["check"], effect="Review clearance after initial design.", owner="Fiber engineer")
        original = deepcopy(self.project)
        report = self.run_project()
        self.assertEqual(self.project, original)
        self.assertGreater(report["activity_forecast"]["check"]["finish"], baseline["activity_forecast"]["check"]["finish"])
        self.assertEqual(report["activity_forecast"]["other"]["finish"], baseline["activity_forecast"]["other"]["finish"])
        self.assertEqual(report["engineering_hours"]["interface"]["expected"], 756)
        fiber = next(r for r in report["stakeholder_reviews"] if r["department"] == "Fiber engineering")
        self.assertEqual((fiber["labor_hours"], fiber["affected_tasks"]), (8, ["check"]))
        self.assertIn("GO 95", report["fiber_review"]["clearance_review"])
        self.assertIn("fiber_clearance_review", {r["code"] for r in report["risks"]})
        row["engineer_decision"] = {"reviewer": "Test engineer", "disposition": "Review recorded for this test.",
                                    "date": self.project["as_of"]}
        self.assertNotIn("fiber_clearance_review", {r["code"] for r in self.run_project()["risks"]})
        row["involved"] = False
        self.assertEqual(self.run_project()["activity_forecast"]["check"]["finish"], baseline["activity_forecast"]["check"]["finish"])

    def test_unknown_department_and_unanswered_involvement_stay_visible(self):
        self.project["stakeholders"] = [{"name": "Distribution", "involved": True, "review_task": "model"}]
        report = self.run_project()
        self.assertEqual(len(report["stakeholder_reviews"]), 6)
        self.assertTrue(all(row["status"] == "pending" for row in report["stakeholder_reviews"]))
        self.assertEqual(report["legacy_stakeholder_inputs"][0]["name"], "Distribution")
        self.assertIn("stakeholder_inputs_pending", {r["code"] for r in report["risks"]})

    def test_contract_allowance_capacity_and_independent_work(self):
        internal = self.run_project()
        self.contract(acquisition_start="2026-11-19")
        report = self.run_project()
        details = report["contracting_review"]
        self.assertEqual(details["ready_date"], date(2026, 11, 19) + timedelta(days=106))
        self.assertEqual(details["calendar_days"], 106)
        self.assertLess(internal["activity_forecast"]["model"]["finish"], report["activity_forecast"]["model"]["finish"])
        self.assertEqual(internal["activity_forecast"]["other"]["finish"], report["activity_forecast"]["other"]["finish"])
        self.assertIn("other", details["parallel_tasks"])
        self.assertNotIn("check", details["parallel_tasks"])
        self.assertEqual(report["scheduled_hours_by_pool"]["vendor"], 8)
        self.assertIn("contract_capacity_unconfirmed", {r["code"] for r in report["risks"]})
        self.project["resources"]["vendor"]["available_until"] = "2026-12-01"
        self.assertIsNone(self.run_project()["activity_forecast"]["model"]["finish"])

    def test_explicit_acquisition_suppresses_allowance(self):
        self.contract(acquisition_start="2026-11-19", acquisition_complete_task="award")
        self.project["tasks"].extend([
            {"id": "solicit", "workdays": 2, "role": "contract_acquisition"},
            {"id": "award", "gate": {"date": "2026-11-25", "confirmed": True}, "depends_on": ["solicit"]},
        ])
        self.project["resources"]["vendor"]["confirmed"] = True
        result = self.run_project()
        self.assertNotIn("contract_acquisition_ready", result["activity_forecast"])
        self.assertEqual(result["contracting_review"]["calendar_days"], 0)
        self.assertEqual(result["contracting_review"]["ready_date"], date(2026, 11, 25))
        self.assertEqual(result["activity_forecast"]["model"]["start"], date(2026, 11, 26))
        self.assertTrue(result["activity_forecast"]["model"]["confirmed"])

    def test_missing_vendor_start_or_capacity_keeps_downstream_undated(self):
        self.contract()
        report = self.run_project()
        self.assertIsNone(report["activity_forecast"]["check"]["finish"])
        self.assertIn("contract_start_unknown", {r["code"] for r in report["risks"]})
        self.project["contract"]["acquisition_start"] = self.project["as_of"]
        for field in ("hours_per_workday", "available_from"):
            with self.subTest(field=field):
                vendor = self.project["resources"]["vendor"]
                value = vendor.pop(field)
                report = self.run_project()
                self.assertIsNone(report["activity_forecast"]["check"]["finish"])
                self.assertIn("vendor_availability_missing", {r["code"] for r in report["risks"]})
                vendor[field] = value

    def test_22_seed_references_do_not_claim_actual_hours(self):
        self.project["permits"] = [{"id": "county", "category": "standard"}]
        result = self.run_project()["historical_comparison"]
        self.assertEqual(result["entries_considered"], 22)
        self.assertEqual(result["matches"][0]["id"], 3)
        self.assertEqual(result["matches"][0]["hours_per_structure"], 16)
        self.assertIsNone(result["matches"][0]["verified_actual_hours"])
        self.assertTrue(result["matches"][0]["differences"])
        self.assertTrue(result["matches"][0]["missing"])
        record = {"benchmark_id": 3, "verified": True, "verified_by": "Test reviewer",
                  "source": "Synthetic actual record for this check", "scope": "Design only",
                  "actual_hours": 675, "structures": 45}
        self.project["verified_historical_actuals"] = [record]
        linked = self.run_project()["historical_comparison"]
        self.assertEqual(linked["matches"][0]["verified_actual_hours"], 675)
        self.assertEqual(linked["verified_actuals"][0]["measured_hours_per_structure"], 15)
        record.pop("verified_by")
        with self.assertRaisesRegex(ValueError, "verification"):
            self.run_project()

    def test_supported_phase_splits_and_unallocated_hours(self):
        result = self.run_project()["engineering_breakdown"]
        self.assertEqual((result["total_hours"], result["unallocated_hours"]), (766.5, 766.5))
        self.assertTrue(all(row["hours"] is None for row in result["phases"]))
        self.assertEqual(sum(row["hours"] for row in result["task_components"]), 766.5)
        self.project["engineering_hours"]["phase_allocation"] = {"method": "task_based", "source": "Estimated by test engineer",
                                                                 "hours": {"scoping": 120}}
        self.project["engineering_hours"]["outside_design_allowances"] = {
            "construction_support": {"low": 40, "high": 80, "source": "Forecast 1, p. 4."}}
        partial = self.run_project()["engineering_breakdown"]
        self.assertEqual(partial["unallocated_hours"], 646.5)
        support = next(row for row in partial["phases"] if row["phase"] == "construction_support")
        self.assertEqual(support["separate_allowance"]["high"], 80)
        self.assertIsNone(support["hours"])
        self.project["engineering_hours"]["phase_allocation"]["hours"]["ifc"] = 700
        with self.assertRaisesRegex(ValueError, "exceed"):
            self.run_project()
        self.project["engineering_hours"]["phase_allocation"] = {
            "method": "interface", "source": "Header Fixed example", "hours": {"construction_support": 76}}
        support = next(row for row in self.run_project()["engineering_breakdown"]["phases"]
                       if row["phase"] == "construction_support")
        self.assertEqual(support["hours"], 76)
        self.assertEqual(support["separate_allowance"]["low"], 40)
        self.assertFalse(support["outside_selected_scope"])

    def test_advanced_conductor_scope_and_review(self):
        self.project["materials"] = [{"id": "option_a", "kind": "advanced_conductor", "standards_review_task": "model"}]
        self.project["conductor_option"] = {"review_status": "confirmed", "reviewer": "Test engineer",
                                            "alternative": "Synthetic option A", "worksheet": "AC Consideration",
                                            "source_workbook": "Test copy of template", "material_id": "option_a",
                                            "standards_review_task": "model", "affected_structures": 4}
        partial = self.run_project()
        self.assertIsNone(partial["engineering_hours"]["interface"]["expected"])
        self.assertIn("advanced_conductor", partial["engineering_breakdown"]["unresolved_affected_structure_counts"])
        self.project["engineering_hours"]["material_adders"]["advanced_conductor"] = {"structures": 4, "expected_rate": 3}
        result = self.run_project()
        self.assertEqual(result["engineering_hours"]["interface"]["expected"], 768)
        self.assertEqual(result["conductor_option_review"]["issues"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
