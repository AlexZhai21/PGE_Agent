"""Engineer handoff, replay and report checks using the actual North Valley inputs."""
from copy import deepcopy
from datetime import date
from pathlib import Path
import unittest

from forecast import Forecast, RULES_PATH, load_json
from review import apply_revision
from report import render_report


EXAMPLES = Path(__file__).with_name("examples")


class ReviewChecks(unittest.TestCase):
    def setUp(self):
        self.project = load_json(EXAMPLES / "north-valley-v2.json")
        self.rules = load_json(RULES_PATH)
        self.base = self.calculate(self.project)

    def calculate(self, project):
        return Forecast(project, self.rules).run()

    def revise(self, previous, edit):
        return apply_revision(self.project, previous, edit, self.calculate)

    def test_recovery_replays_preserves_pm_submission_and_previous_conflicts(self):
        change = load_json(EXAMPLES / "recover-order.json")
        result = self.revise(self.base, change)
        self.assertEqual(result["status"], "unverified")
        self.assertEqual(result["milestones"]["in_service"]["forecast_or_actual"], date(2027, 12, 15))
        self.assertEqual(result["original_submission"]["materials"][1]["planned_order"], "2027-07-12")
        self.assertEqual(result["input_snapshot"]["materials"][1]["planned_order"], "2027-05-28")
        self.assertEqual(result["original_submission"]["submitted_milestones"], self.project["submitted_milestones"])
        history = result["revision_history"][0]
        self.assertIn("calc:delivery_miss:frp", history["resolved_risks"])
        self.assertEqual(history["prior_run_id"], self.base["run_id"])
        self.assertEqual(history["prior_issues"], self.base["risks"])
        self.assertEqual(result["run_id"], self.revise(self.base, change)["run_id"])
        self.assertTrue(any(r["code"] == "unverified_gate" for r in result["risks"]))

    def test_confirming_a_report_does_not_remove_active_conflicts(self):
        confirm = {"reviewer": "Test engineer", "reviewed_on": self.project["as_of"], "reason": "Review the infeasible forecast.",
                   "decision": "confirmed"}
        with self.assertRaisesRegex(ValueError, "Acknowledge"):
            self.revise(self.base, confirm)
        confirm["acknowledge_risks"] = self.base["review"]["acknowledgment_required"]
        confirmed = self.revise(self.base, confirm)
        self.assertEqual(confirmed["status"], "infeasible_as_entered")
        self.assertEqual(confirmed["review"]["status"], "confirmed")
        self.assertEqual(confirmed["review"]["acknowledgment_required"], [])
        change = load_json(EXAMPLES / "recover-order.json")
        change["changes"][0]["value"] = "2027-07-19"
        later = self.revise(confirmed, change)
        self.assertIn("calc:delivery_miss:frp", later["review"]["acknowledgment_required"])
        self.assertEqual(len(later["revision_history"]), 2)

    def test_sourced_candidates_and_engineer_added_risk_remain_traceable(self):
        r = self.revise(self.base, load_json(EXAMPLES / "candidate-excerpt.json"))
        r = self.revise(r, load_json(EXAMPLES / "add-field-risk.json"))
        found = [row for row in r["risks"] if row["origin"] == "AA / business case candidate"]
        self.assertEqual({row["category"] for row in found}, {"environmental","permitting"})
        self.assertTrue(all("fictional" in row["evidence"] for row in found))
        engineer = next(row for row in r["risks"] if row["id"] == "engineer:access-01")
        self.assertEqual(engineer["owner"], "Land representative")
        self.assertEqual(engineer["likelihood"], "Pending")
        for row in r["risks"]:
            for key in ("id","origin","category","evidence","affected_milestone","impact","action","owner","review_status","likelihood"):
                self.assertTrue(row[key])
        self.assertEqual(len(r["revision_history"]), 2)
        self.assertEqual(r["review"]["status"], "reviewed")

    def test_rejects_stale_edits_unattributed_edits_and_original_date_overwrites(self):
        edit = load_json(EXAMPLES / "recover-order.json")
        for path in (["submitted_milestones","ifc","date"], ["target_ifc"], ["construction_start"]):
            test = deepcopy(edit)
            test["changes"][0]["path"] = path
            with self.assertRaisesRegex(ValueError, "original submission"):
                self.revise(self.base, test)
        with self.assertRaisesRegex(ValueError, "different base run"):
            self.revise(self.base, dict(edit, base_run_id="unrelated"))
        with self.assertRaisesRegex(ValueError, "reviewer"):
            self.revise(self.base, dict(edit, reviewer=""))

    def test_missing_resource_or_null_scope_returns_reviewable_report(self):
        self.project["resources"]["design"].pop("hours_per_workday")
        self.assertIn("resource_capacity_missing", {r["code"] for r in self.calculate(self.project)["risks"]})
        minimal = {"name": "Scope in progress", "as_of": "2026-11-19", "target_ifc": "2027-09-30",
                   "permits": None, "materials": None, "stakeholders": None, "contracted_engineering": None}
        report = self.calculate(minimal)
        self.assertEqual(report["status"], "unverified")
        self.assertEqual(report["original_submission"], minimal)
        self.assertIn("delivery_mode_pending", {r["code"] for r in report["risks"]})
        self.assertIn("Scope in progress", render_report(report))

    def test_meeting_report_reconciles_exported_quantities_and_dates(self):
        meeting = self.calculate(load_json(EXAMPLES / "north-valley-meeting.json"))
        text = render_report(meeting)
        frp = meeting["materials"]["frp"]
        for key in ("policy_delivery_target", "unbuffered_order_by", "buffered_order_by", "entered_site_need_by"):
            self.assertIn(str(frp[key]), text)
        for key in ("external_ifc", "buffered_ifc", "run_id"):
            self.assertIn(str(meeting[key]), text)
        for amount in (meeting["engineering_hours"]["interface"]["expected"], meeting["engineering_hours"]["task_based"]["hours"]):
            self.assertIn(str(amount), text)
        self.assertIn("calc:delivery_miss:frp", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
