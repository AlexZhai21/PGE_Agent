"""Scheduling acceptance checks. Run with python3 check_schedule.py."""
from datetime import date
from pathlib import Path
import unittest

from forecast import Forecast, RULES_PATH, load_json


def d(value):
    return date.fromisoformat(value)


class ScheduleChecks(unittest.TestCase):
    def setUp(self):
        self.p = load_json(Path(__file__).with_name("examples") / "north-valley.json")
        self.rules = load_json(RULES_PATH)
        self.p.update(policy="meeting_2026_11_13", construction_start="2027-11-18")

    def run_plan(self):
        return Forecast(self.p, self.rules).run()

    def test_meeting_targets_release_constraint_and_physical_deadline(self):
        f = self.run_plan()
        self.assertEqual(f["buffered_ifc"], d("2027-08-16"))
        self.assertEqual(f["milestones"]["ifc"]["forecast"], d("2027-08-19"))
        self.assertEqual(f["external_ifc_forecast"], d("2027-10-03"))
        m = f["materials"]["frp"]
        self.assertEqual(m["entered_site_need_by"], d("2027-11-17"))
        self.assertEqual(m["policy_delivery_target"], d("2027-04-22"))
        self.assertEqual(m["unbuffered_order_by"], d("2026-12-03"))
        self.assertEqual(m["buffered_order_by"], d("2026-11-19"))
        self.assertEqual(m["release_ready"], d("2027-04-13"))
        self.assertEqual(m["release_days_after_action"], 145)
        self.assertEqual(m["earliest_delivery_from_release"], d("2027-08-31"))
        release = next(r for r in f["risks"] if r["target"] == "frp" and r["code"] == "release_after_order_deadline")
        self.assertEqual(release["conflict_type"], "planning_buffer_miss")
        self.assertIn("design_30", release["controlling_constraints"])

    def test_proposed_start_kept_when_frp_controls_window(self):
        self.p["submitted_milestones"] = {"construction_start": {"date": "2027-11-18", "label": "PM field start"}}
        f = self.run_plan()
        w, start = f["window_conflicts"]["construction"], f["milestones"]["construction_start"]
        self.assertEqual((w["earliest_start"], w["earliest_finish_without_window"], w["gap_days"]),
                         (d("2027-11-30"), d("2027-12-23"), 8))
        self.assertIn("delivery:frp", w["constraints"])
        self.assertEqual(start["conditional_days_after_submitted"], 12)
        self.assertEqual((start["submitted"], start["source_label"]), (d("2027-11-18"), "PM field start"))
        self.assertIsNone(start["forecast"])
        self.p["materials"][1]["planned_order"] = "2027-05-28"
        recovered = self.run_plan()
        self.assertEqual(recovered["milestones"]["construction_start"]["forecast"], d("2027-11-19"))
        self.assertEqual(recovered["milestones"]["in_service"]["forecast"], d("2027-12-15"))
        self.assertFalse(recovered["milestones"]["in_service"]["confirmed_dependencies"])
        self.assertEqual(recovered["milestones"]["construction_start"]["submitted"], start["submitted"])

    def test_explicit_early_site_date_controls_action_and_shipping_is_applied_once(self):
        item = self.p["materials"][1]
        item.update(need_by="2027-04-01", shipping_basis="excluded", shipping_days=9)
        m = self.run_plan()["materials"]["frp"]
        self.assertEqual(m["policy_delivery_target"], d("2027-04-22"))
        self.assertEqual(m["need_by"], d("2027-04-01"))
        self.assertEqual((m["need_by"] - m["unbuffered_order_by"]).days, 149)
        self.assertEqual((m["unbuffered_order_by"] - m["buffered_order_by"]).days, 14)
        self.assertEqual((m["forecast_receipt"] - m["modeled_order"]).days, 149)
        del item["shipping_days"]
        f = self.run_plan()
        self.assertIsNone(f["materials"]["frp"]["unbuffered_order_by"])
        self.assertIsNone(f["materials"]["frp"]["forecast_receipt"])
        self.assertIn("shipping_unverified", {r["code"] for r in f["risks"]})

    def test_missing_construction_anchor_does_not_create_meeting_target(self):
        del self.p["construction_start"]
        del self.p["material_need_by"]
        f = self.run_plan()
        self.assertIsNone(f["materials"]["frp"]["policy_delivery_target"])
        self.assertIsNone(f["materials"]["frp"]["buffered_order_by"])
        self.assertIn("construction_anchor_missing", {r["code"] for r in f["risks"]})
        self.p["policy"] = "v2"
        m = self.run_plan()["materials"]["frp"]
        self.assertEqual(m["need_by"], d("2027-12-23"))
        self.assertEqual(m["need_basis"], "external IFC + 12 weeks")

    def test_missed_outage_window_and_unconfirmed_permit(self):
        outage = next(t for t in self.p["tasks"] if t.get("role") == "outage")
        outage["gate"] = {"date": "2027-11-19", "confirmed": True}
        outage["depends_on"] = ["delivery:frp"]
        f = self.run_plan()
        conflict = next(r for r in f["risks"] if r["code"] == "gate_missed")
        self.assertEqual((conflict["target"], conflict["calendar_days"]), ("outage_release", 10))
        self.assertIn("delivery:frp", conflict["controlling_constraints"])
        self.assertIsNone(f["milestones"]["in_service"]["forecast_or_actual"])
        self.assertTrue(any(r["code"] == "unverified_gate" and r["target"] == "county_approval" for r in f["risks"]))

    def test_zero_capacity_and_partially_completed_work(self):
        self.p["as_of"] = "2027-03-02"
        task = self.p["tasks"][0]
        task.update(actual_start="2027-03-01", remaining_hours=6)
        self.p["milestone_tasks"]["engineering_start"] = task["id"]
        f = self.run_plan()
        self.assertEqual(f["activity_forecast"]["scoping"]["finish"], d("2027-03-02"))
        self.assertEqual(f["milestones"]["engineering_start"]["actual_date"], d("2027-03-01"))
        del task["remaining_hours"]
        f = self.run_plan()
        self.assertIsNone(f["activity_forecast"]["scoping"]["finish"])
        self.assertIn("progress_remaining_unknown", {r["code"] for r in f["risks"]})
        del task["actual_start"]
        self.p["resources"]["design"]["hours_per_workday"] = 0
        self.assertIn("no_resource_capacity", {r["code"] for r in self.run_plan()["risks"]})

    def test_orders_receipts_and_kickoff_are_different_events(self):
        self.p["milestone_tasks"]["kickoff"] = "scoping"
        f = self.run_plan()
        self.assertEqual(f["milestones"]["kickoff"]["forecast"], d("2027-03-01"))
        self.assertEqual(f["milestones"]["materials_ordered"]["forecast"], d("2027-07-12"))
        self.assertEqual(f["milestones"]["materials_delivered"]["forecast"], d("2027-11-29"))
        self.p["tasks"].append({"id": "pm_kickoff", "gate": {"date": "2027-03-02", "confirmed": True}})
        self.p["milestone_tasks"]["kickoff"] = "pm_kickoff"
        self.assertEqual(self.run_plan()["milestones"]["kickoff"]["forecast"], d("2027-03-02"))

    def test_actual_order_and_receipt_and_supplier_unknown(self):
        item = self.p["materials"][1]
        item.update(actual_order="2026-01-10", receipt_date="2026-11-05", receipt_confirmed=True, received=True)
        f = self.run_plan()
        self.assertEqual(f["materials"]["frp"]["order_status"], "ordered")
        self.assertTrue(f["materials"]["frp"]["received"])
        self.assertTrue(f["activity_forecast"]["delivery:frp"]["actual"])
        self.assertFalse(f["materials"]["acsr"]["supplier_confirmed"])

    def test_v2_ifc_buffer_miss_before_external_target_is_warning(self):
        self.p["policy"] = "v2"
        next(t for t in self.p["tasks"] if t["id"] == "final_design")["earliest_start"] = "2027-08-02"
        f = self.run_plan()
        self.assertGreater(f["milestones"]["ifc"]["forecast"], f["buffered_ifc"])
        self.assertLess(f["milestones"]["ifc"]["forecast"], f["external_ifc"])
        r = next(r for r in f["risks"] if r["code"] == "internal_ifc_buffer")
        self.assertEqual((r["level"], r["conflict_type"]), ("warning", "planning_buffer_miss"))

    def test_future_actual_and_invalid_policy_days_are_rejected(self):
        task = self.p["tasks"][0]
        for field in ("actual_start", "actual_finish"):
            with self.subTest(field=field):
                task[field] = "2027-03-01"
                with self.assertRaisesRegex(ValueError, field):
                    self.run_plan()
                del task[field]
        policy = self.rules["policies"]["meeting_2026_11_13"]
        for value in (-1, 2.5, True):
            with self.subTest(value=value):
                policy["ifc_buffer_days"] = value
                with self.assertRaisesRegex(ValueError, "ifc_buffer_days"):
                    self.run_plan()
        policy["ifc_buffer_days"] = 45
        self.p["target_ifc"] = "2027-02-30"
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_unconfirmed_internal_staff_propagates_to_ifc(self):
        self.p["resources"]["checking"]["confirmed"] = False
        f = self.run_plan()
        self.assertFalse(f["milestones"]["ifc"]["confirmed_dependencies"])
        self.assertIn("resource_capacity_unconfirmed", {r["code"] for r in f["risks"]})


if __name__ == "__main__":
    unittest.main(verbosity=2)
