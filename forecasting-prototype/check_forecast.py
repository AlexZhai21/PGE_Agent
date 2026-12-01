"""Regression checks for the source rules and the planning scenarios."""

from copy import deepcopy
from datetime import date
from pathlib import Path
import unittest

from forecast import Forecast, RULES_PATH, load_json


class ForecastChecks(unittest.TestCase):
    def setUp(self):
        self.rules = load_json(RULES_PATH)
        self.project = load_json(Path(__file__).with_name("examples") / "north-valley.json")

    def forecast(self):
        return Forecast(self.project, self.rules).run()

    def test_north_valley_calculates_effort_and_required_dates(self):
        result = self.forecast()
        self.assertEqual(result["complexity"]["class"], "high")
        self.assertEqual(result["buffered_ifc"], date(2027, 8, 31))
        self.assertEqual(result["milestones"]["design30"]["required"], date(2027, 4, 13))
        self.assertEqual(result["milestones"]["design60"]["required"], date(2027, 6, 22))
        self.assertEqual(result["milestones"]["permit_submit:county"]["required"], date(2027, 6, 8))
        self.assertEqual(result["engineering_hours"]["interface"]["expected"], 756)
        self.assertEqual(result["engineering_hours"]["task_based"]["hours"], 766.5)

    def test_procurement_buffer_is_applied_once(self):
        self.project["material_need_by"] = "2027-12-15"
        material = self.forecast()["materials"]["acsr"]
        self.assertEqual(material["unbuffered_order_by"], date(2027, 7, 28))
        self.assertEqual(material["policy_order_by"], date(2027, 6, 28))

    def test_late_delivery_blocks_construction_and_earlier_order_reopens_plan(self):
        result = self.forecast()
        self.assertEqual(result["status"], "infeasible_as_entered")
        self.assertIsNone(result["milestones"]["in_service"]["forecast_or_actual"])
        delay = next(r for r in result["risks"] if r["code"] == "delivery_miss")
        self.assertEqual((delay["target"], delay["calendar_days"]), ("frp", 12))
        self.assertEqual(result["materials"]["frp"]["prior_workday_if_needed"], date(2027, 5, 28))
        self.project["materials"][1]["planned_order"] = "2027-05-28"
        earlier = self.forecast()
        self.assertEqual(earlier["status"], "unverified")
        self.assertEqual(earlier["milestones"]["in_service"]["forecast_or_actual"], date(2027, 12, 15))

    def test_contracting_changes_capacity_and_vendor_dates(self):
        before = self.forecast()
        self.project["contracted_engineering"] = True
        self.project["resources"]["vendor"] = {
            "hours_per_workday": 20, "available_from": "2027-08-25", "contracted": True, "confirmed": False
        }
        task = next(t for t in self.project["tasks"] if t["id"] == "final_design")
        task["resource"] = "vendor"
        self.assertLess(before["milestones"]["ifc"]["forecast_or_actual"],
                        self.forecast()["milestones"]["ifc"]["forecast_or_actual"])
        self.assertIn("contract_capacity_unconfirmed", {r["code"] for r in self.forecast()["risks"]})
        self.project["contracted_engineering"] = False
        with self.assertRaisesRegex(ValueError, "contracting is disabled"):
            self.forecast()

    def test_shared_capacity_and_project_calendar(self):
        self.project["as_of"] = "2027-05-28"
        self.project["tasks"] = [
            {"id": "a", "hours": 8, "resource": "design"},
            {"id": "b", "hours": 8, "resource": "design"},
        ]
        self.project["milestone_tasks"] = {}
        for material in self.project["materials"]:
            material.pop("release_task")
        result = self.forecast()
        self.assertEqual(result["activity_forecast"]["a"]["finish"], date(2027, 5, 28))
        self.assertEqual(result["activity_forecast"]["b"]["finish"], date(2027, 6, 1))
        self.assertEqual(result["scheduled_hours_by_pool"]["design"], 16)

    def test_unknown_material_and_required_outage_are_visible(self):
        self.project["materials"][1]["kind"] = "optical_sensor"
        self.project["tasks"] = [t for t in self.project["tasks"] if t["id"] != "outage_release"]
        self.project["tasks"][-1]["depends_on"].remove("outage_release")
        result = self.forecast()
        self.assertIsNone(result["materials"]["frp"]["policy_order_by"])
        codes = {row["code"] for row in result["risks"]}
        self.assertTrue({"no_policy_lead", "outage_missing", "dependency_undated"} <= codes)
        self.assertEqual(result["status"], "unverified")

    def test_tsp_and_pending_percentage_policy(self):
        self.project["materials"][1]["kind"] = "tsp"
        self.project["complexity_inputs"]["tier3"] = True
        result = self.forecast()
        self.assertEqual(result["complexity"]["class"], "very_high")
        tsp = result["materials"]["frp"]
        self.assertEqual((tsp["policy_order_by"] - tsp["tsp_engineering_start_by"]).days, 140)
        self.assertIsNone(result["engineering_hours"]["interface"]["expected"])
        self.assertEqual(result["engineering_hours"]["interface"]["material_adjusted_subtotal"]["expected"], 756)

    def test_dependency_cycle_gives_input_error(self):
        project = deepcopy(self.project)
        project["tasks"][0]["depends_on"] = ["release_ifc"]
        with self.assertRaisesRegex(ValueError, "Dependency cycle"):
            Forecast(project, self.rules).run()


if __name__ == "__main__":
    unittest.main(verbosity=2)
