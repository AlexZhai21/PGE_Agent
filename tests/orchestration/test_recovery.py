from datetime import date
from uuid import uuid4

import pytest

from pge_agent.contracts.group2 import Finding
from pge_agent.models import ProjectRecord
from pge_agent.orchestration import reports
from pge_agent.orchestration.review import review_prompt
from pge_agent.orchestration.sessions import SessionStore
from pge_agent.orchestration.state import BlockerSubmission, ConfirmationSubmission, ReviewSubmission
from pge_agent.providers.demo.group2 import DemoEngineeringProvider
from pge_agent.providers.group2.client import EngineeringClient
from pge_agent.providers.group2.pilot import DecemberPilot


def guard(view):
    return dict(actor="Engineer", expected_revision=view.checkpoint.revision, submission_id=uuid4(),
                interrupt_id=view.interrupt.interrupt_id)


def confirm(store, *, demo):
    first = store.start(ProjectRecord(project_type="T-Line"), as_of=date(2026, 12, 6), demo=demo)
    return store.resume(first.checkpoint.session_id, ConfirmationSubmission(
        **guard(first), construction_start=date(2027, 11, 15), affected_locations=2,
    ))


def test_failed_provider_retries_same_node_and_revision(tmp_path):
    class Flaky(DecemberPilot):
        rule_calls = 0
        material_calls = 0

        def initialize_rules(self, request):
            self.rule_calls += 1
            return super().initialize_rules(request)

        def check_material_feasibility(self, request):
            self.material_calls += 1
            if self.material_calls == 1:
                raise TimeoutError
            return super().check_material_feasibility(request)

    provider = Flaky()
    store = SessionStore(tmp_path, engineering=EngineeringClient(provider))
    failed = confirm(store, demo=False)
    assert failed.status == "error" and "N05" in failed.recovery_note
    recovered = SessionStore(tmp_path, engineering=EngineeringClient(provider)).recover(failed.checkpoint.session_id)
    assert recovered.status == "awaiting_review" and recovered.checkpoint.revision == 2
    assert (provider.rule_calls, provider.material_calls) == (1, 2)


def test_schedule_blocker_with_data_and_targeted_conductor_correction(tmp_path):
    class Screen(DemoEngineeringProvider):
        def calculate_schedule(self, req):
            result = super().calculate_schedule(req)
            if not req.project.conductor or not req.project.conductor.required_ampacity:
                finding = Finding(rule_id="ampacity", id="ampacity", kind="missing_required", severity="blocker",
                                  message="Confirm the required ampacity.", affected_fields=["conductor.required_ampacity"])
                return result.model_copy(update={"findings": [finding]})
            return result

    store = SessionStore(tmp_path, engineering=EngineeringClient(Screen(), allow_demo=True))
    blocked = confirm(store, demo=True)
    sid = blocked.checkpoint.session_id
    assert blocked.status == "awaiting_blocker_resolution" and blocked.checkpoint.results.validation is None
    assert blocked.interrupt.editable_paths == ["conductor.required_ampacity"]
    def submit(view, **changes):
        return BlockerSubmission(**guard(view), reason="Check ampacity", **changes)
    with pytest.raises(ValueError, match="outside the scope"):
        store.resume(sid, submit(blocked, changes={"conductor.season": "winter"}))
    blocked = store.resume(sid, submit(blocked, action="recheck"))
    fixed = store.resume(sid, submit(blocked, changes={"conductor.required_ampacity": 200}))
    assert fixed.status == "awaiting_review" and fixed.checkpoint.project.conductor.required_ampacity == 200
    blocked = confirm(store, demo=True)
    stopped = store.resume(blocked.checkpoint.session_id, submit(blocked, action="save_diagnostic"))
    assert stopped.status == "diagnostic" and stopped.checkpoint.acceptance is None
    assert stopped.checkpoint.results.schedule.findings and stopped.checkpoint.blocked_diagnostic


def test_report_errors_block_acceptance_with_feasible_verdict(tmp_path, monkeypatch):
    original_refs = reports.report_refs
    monkeypatch.setattr(reports, "report_refs", lambda *args: {})
    store = SessionStore(tmp_path, engineering=EngineeringClient(DemoEngineeringProvider(), allow_demo=True))
    view = confirm(store, demo=True)
    assert reports.validation_state(view.checkpoint) == "feasible"
    assert "Missing calculation reference for hours.total." in view.interrupt.report.integrity_errors
    assert not view.interrupt.acceptance_allowed
    with pytest.raises(ValueError, match="report integrity"):
        store.resume(view.checkpoint.session_id, ReviewSubmission(
            **guard(view), action="accept", report_pdf_sha256=view.interrupt.report.pdf))
    view.checkpoint.draft_reports[-1].integrity_errors = None
    assert not review_prompt(view.checkpoint).acceptance_allowed
    monkeypatch.setattr(reports, "report_refs", original_refs)
    revised = store.resume(view.checkpoint.session_id, ReviewSubmission(
        **guard(view), action="recheck", reason="Regenerate the checked report"))
    assert revised.checkpoint.revision == 3 and revised.interrupt.report.integrity_errors == []
    assert revised.checkpoint.project == view.checkpoint.project
