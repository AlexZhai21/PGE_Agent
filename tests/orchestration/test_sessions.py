import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pge_agent.models import ProjectRecord
from pge_agent.orchestration import graph as forecast_graph
from pge_agent.orchestration.sessions import SessionConflict, SessionStore
from pge_agent.orchestration.state import ConfirmationSubmission, SessionView


def submission_for(view, **overrides):
    project_type = "T-Line" if "project_type" in view.interrupt.allowed_fields else None
    return ConfirmationSubmission.model_validate({
        "expected_revision": view.checkpoint.revision,
        "interrupt_id": view.interrupt.interrupt_id,
        "submission_id": uuid4(),
        "actor": "Engineer",
        "project_type": project_type,
        "construction_start": "2027-11-15",
        "affected_locations": 42,
        **overrides,
    })


def test_pause_survives_process_exit(tmp_path):
    command = """
import sys
from datetime import date
from pge_agent.models import ProjectRecord
from pge_agent.orchestration.sessions import SessionStore

store = SessionStore(sys.argv[1])
project = ProjectRecord(
    project_name="North Valley", circuit_structures=120, construction_start=date(2027, 11, 1)
)
print(store.start(project, as_of=date(2026, 12, 6), demo=True).model_dump_json())
"""
    result = subprocess.run(
        [sys.executable, "-c", command, str(tmp_path)], check=True, text=True, capture_output=True
    )
    original = SessionView.model_validate(json.loads(result.stdout))
    store = SessionStore(tmp_path)
    session_id = original.checkpoint.session_id
    restored = store.inspect(session_id)
    assert restored == original
    assert restored.status == "awaiting_initial_confirmation"
    assert restored.interrupt.affected_locations is None
    assert restored.interrupt.circuit_structures == 120
    assert restored.checkpoint.as_of == date(2026, 12, 6)

    submission = submission_for(restored)
    resumed = store.resume(session_id, submission)
    assert resumed.status == "awaiting_review"
    assert not resumed.interrupt.acceptance_allowed
    checkpoint = resumed.checkpoint
    assert checkpoint.demo
    assert (checkpoint.revision, checkpoint.parent_revision) == (2, 1)
    assert checkpoint.source_project.construction_start == date(2027, 11, 1)
    assert checkpoint.project.construction_start == date(2027, 11, 15)
    assert checkpoint.project.confirmed_start == checkpoint.confirmations.construction_start.value
    assert checkpoint.confirmations.affected_locations.value == 42
    assert checkpoint.confirmations.affected_locations.actor == "Engineer"
    assert checkpoint.revisions[0].changes["construction_start"] == ("2027-11-01", "2027-11-15")
    assert store.inspect(session_id) == resumed

    with pytest.raises(SessionConflict, match="already been applied"):
        store.resume(session_id, submission)
    with pytest.raises(SessionConflict, match="revision has changed"):
        store.resume(session_id, submission_for(restored))
    assert store.inspect(session_id) == resumed
    assert store.runs.list() == []


def test_wrong_interrupt_and_invalid_values_leave_pause_intact(tmp_path):
    store = SessionStore(tmp_path)
    view = store.start(ProjectRecord(), as_of=date(2026, 12, 6))
    session_id = view.checkpoint.session_id
    with pytest.raises(SessionConflict, match="interrupt is no longer current"):
        store.resume(session_id, submission_for(view, interrupt_id="wrong"))
    with pytest.raises(ValidationError):
        submission_for(view, actor="   ", affected_locations=True)
    assert store.inspect(session_id) == view


def test_concurrent_resume_cannot_create_an_extra_revision(tmp_path, monkeypatch):
    entered = Event()
    release = Event()
    real_interrupt = forecast_graph.interrupt

    def paused_resume(payload):
        result = real_interrupt(payload)
        entered.set()
        assert release.wait(timeout=5)
        return result

    monkeypatch.setattr(forecast_graph, "interrupt", paused_resume)
    store = SessionStore(tmp_path)
    view = store.start(ProjectRecord(), as_of=date(2026, 12, 6))
    session_id = view.checkpoint.session_id
    with ThreadPoolExecutor() as executor:
        pending = executor.submit(store.resume, session_id, submission_for(view))
        try:
            assert entered.wait(timeout=5)
            with pytest.raises(SessionConflict, match="already executing"):
                SessionStore(tmp_path).resume(session_id, submission_for(view))
        finally:
            release.set()
        assert pending.result().checkpoint.revision == 2
    assert len(store.inspect(session_id).checkpoint.revisions) == 1


def test_north_valley_aa_requires_value_confirmation(tmp_path):
    from pathlib import Path

    document = Path(__file__).resolve().parents[2] / "examples" / "north-valley-synthetic-aa.pdf"
    store = SessionStore(tmp_path)
    view = store.start_aa(document.read_bytes(), document.name, as_of=date(2026, 12, 6))
    assert view.checkpoint.demo
    assert view.interrupt.construction_start == date(2027, 11, 18)
    assert view.interrupt.affected_locations == 42
    assert view.interrupt.circuit_structures == 110
    assert not view.checkpoint.project.confirmed_start
    assert not view.checkpoint.confirmations.affected_locations
    facts = [fact for fact in view.checkpoint.evidence if fact.field == "affected_locations"]
    assert any(fact.page and fact.status == "proposed" for fact in facts)

    session_id = view.checkpoint.session_id
    with pytest.raises(ValueError, match="outside the fields"):
        store.resume(session_id, submission_for(view, project_type="T-Line"))
    approved = store.resume(session_id, submission_for(view, affected_locations=36))
    assert approved.checkpoint.source_project.affected_locations == 42
    assert approved.checkpoint.project.affected_locations == 36
    revised_facts = [e for e in approved.checkpoint.evidence if e.field == "affected_locations"]
    assert any(e.origin == "document" and e.value == "42" and e.status == "superseded" for e in revised_facts)
    assert any(e.origin == "user" and e.value == 36 and e.status == "confirmed" for e in revised_facts)


def test_substation_aa_routes_to_scope_diagnostic(tmp_path):
    import pymupdf

    with pymupdf.open() as document:
        page = document.new_page()
        page.insert_text((48, 72), "Project Name: Test Substation\nProject Type: Substation Automation")
        pdf = document.tobytes()

    view = SessionStore(tmp_path).start_aa(pdf, "test-substation.pdf", as_of=date(2026, 12, 6))
    assert view.status == "unsupported_scope"
    assert view.checkpoint.project.project_name == "Test Substation"
    assert view.checkpoint.revision == 1
    assert view.interrupt is None
    assert view.checkpoint.results.rules is None


def test_material_blocker_pauses_before_history_and_rechecks_on_revision(tmp_path):
    from pge_agent.contracts.group2 import Finding, MaterialCheck
    from pge_agent.orchestration.state import BlockerSubmission
    from pge_agent.providers.group2.client import EngineeringClient, result_for
    from pge_agent.providers.group2.pilot import DecemberPilot
    from pge_agent.providers.group1 import UnavailableRetriever

    calls = []

    class Engineering(DecemberPilot):
        def check_material_feasibility(self, request):
            calls.append("materials")
            if not request.project.materials[0].reserved:
                return result_for(
                    "check_material_feasibility", request, self.version,
                    status="available",
                    data=MaterialCheck(feasibility="unknown", materials=[]),
                    findings=[Finding(
                        id="reservation", rule_id="supplier-reservation", kind="missing_required",
                        severity="blocker", message="Verify the reservation.",
                        affected_fields=["materials.wire.reserved"], affected_material_ids=["wire"],
                    )],
                )
            return super().check_material_feasibility(request)

    class History(UnavailableRetriever):
        def retrieve(self, project):
            calls.append("history")
            return super().retrieve(project)

    from pge_agent.contracts.group2 import EngineeringProject

    project = EngineeringProject.model_validate({
        "project_type": "Transmission line",
        "circuit_structures": 110,
        "materials": [{"name": "Conductor", "material_id": "wire"}],
    })
    store = SessionStore(tmp_path, engineering=EngineeringClient(Engineering()), retriever=History())
    initial = store.start(project, as_of=date(2026, 12, 6))
    assert calls == []
    session_id = initial.checkpoint.session_id
    blocked = store.resume(session_id, submission_for(initial))
    assert calls == ["materials"]
    assert blocked.status == "awaiting_blocker_resolution"
    assert blocked.interrupt.material_fields == {"wire": ["reserved"]}

    patch = {
        "submission_id": uuid4(), "expected_revision": 2, "interrupt_id": blocked.interrupt.interrupt_id,
        "actor": "Engineer", "reason": "Supplier confirmed the reservation.",
    }
    with pytest.raises(ValueError, match="outside the scope"):
        store.resume(session_id, BlockerSubmission(**patch, materials={"wire": {"lead_weeks": 9}}))
    assert store.inspect(session_id) == blocked

    approved = store.resume(session_id, BlockerSubmission(**patch, materials={"wire": {"reserved": True}}))
    assert calls == ["materials", "materials", "history"]
    assert approved.checkpoint.revision == 3
    assert approved.checkpoint.confirmations == blocked.checkpoint.confirmations
    assert approved.checkpoint.rule_snapshot == blocked.checkpoint.rule_snapshot
    assert approved.checkpoint.results.material.data.feasibility == "unknown"
    assert approved.checkpoint.results.historical.status == "unavailable"
    assert approved.checkpoint.results.hours.data.expected == 504
    assert approved.checkpoint.context_ready
    assert approved.checkpoint.revisions[-1].reason == patch["reason"]


def test_two_engineer_revisions_blocker_recovery_and_exact_pdf_acceptance(tmp_path, monkeypatch):
    from pge_agent.contracts.group2 import EngineeringHours, Finding, MaterialCheck
    from pge_agent.orchestration.state import BlockerSubmission, ReviewSubmission
    from pge_agent.providers.demo.group2 import DemoEngineeringProvider
    from pge_agent.providers.group2.client import EngineeringClient
    from group2_forecasting.pilot import location_estimate

    monkeypatch.delenv("PGE_PLANNER_API_KEY", raising=False)

    import os

    if not os.getenv("PGE_TEST_REAL_PDF"):
        import pymupdf
        from pge_agent.orchestration import reports

        def render_test_pdf(record):
            with pymupdf.open() as document:
                document.new_page().insert_text((48, 72), record.run_id)
                return document.tobytes()

        monkeypatch.setattr(reports, "render_pdf", render_test_pdf)


    class IntegratedDemo(DemoEngineeringProvider):
        def check_material_feasibility(self, request):
            if request.project.materials and not request.project.materials[0].reserved:
                finding = Finding(
                    id="synthetic:reservation", rule_id="synthetic-reservation", kind="missing_required",
                    severity="blocker", message="Verify the synthetic supplier reservation.",
                    affected_material_ids=["wire"], affected_fields=["materials.wire.reserved"],
                )
                return self._result(
                    "check_material_feasibility", request, MaterialCheck(feasibility="unknown", materials=[]),
                    findings=[finding],
                )
            return super().check_material_feasibility(request)

        def calculate_hours(self, request):
            project = request.project
            kind = project.interface if project.interface_confirmed else None
            total, rate = location_estimate(project.affected_locations, kind)
            data = EngineeringHours(
                affected_locations=project.affected_locations, rate_per_location=rate,
                baseline=total, expected=total, labor_scope="Synthetic pilot estimate",
            )
            return self._result(
                "calculate_hours", request, data,
                {"affected_locations": "locations", "rate_per_location": "hours/location",
                 "baseline": "hours", "expected": "hours"},
            )

    provider = EngineeringClient(IntegratedDemo(), allow_demo=True)
    store = SessionStore(tmp_path, engineering=provider)
    project = ProjectRecord(project_name="Integrated demo", project_type="Transmission line", circuit_structures=110)
    first = store.start(project, as_of=date(2026, 12, 6), demo=True)
    session_id = first.checkpoint.session_id
    first = store.resume(session_id, submission_for(first))
    assert first.status == "awaiting_review"
    assert first.checkpoint.results.hours.data.expected == 504
    assert first.checkpoint.planning_attempts[0].fallback
    initial_pdf = store.artifact(session_id, 2, "pdf")
    assert initial_pdf.startswith(b"%PDF-")

    def review(view, **kwargs):
        return ReviewSubmission(
            expected_revision=view.checkpoint.revision, interrupt_id=view.interrupt.interrupt_id,
            submission_id=uuid4(), actor="Engineer", **kwargs,
        )

    second = store.resume(session_id, review(
        first, action="revise", reason="Confirmed work type and access risk.", confirm_interface=True,
        changes={"interface": "distribution", "engineer_risks": ["Confirm access with field team."]},
    ))
    assert second.checkpoint.results.hours.data.expected == 672
    assert second.checkpoint.revision == 3
    blocked = store.resume(session_id, review(
        second, action="revise", reason="Added lead-time material.",
        changes={"materials": [{"name": "Conductor", "material_id": "wire"}]},
    ))
    assert blocked.status == "awaiting_blocker_resolution"
    assert blocked.checkpoint.results.historical is None
    third = store.resume(session_id, BlockerSubmission(
        submission_id=uuid4(), expected_revision=4, interrupt_id=blocked.interrupt.interrupt_id,
        actor="Engineer", reason="Confirmed supplier reservation.", materials={"wire": {"reserved": True}},
    ))
    assert third.checkpoint.revision == 5
    assert third.checkpoint.project.engineer_risks == ["Confirm access with field team."]
    assert third.checkpoint.confirmations == first.checkpoint.confirmations
    assert third.interrupt.acceptance_allowed
    assert store.artifact(session_id, 2, "pdf") == initial_pdf
    assert b"Confirm access with field team." in store.artifact(session_id, 5, "html")
    with pytest.raises(ValueError, match="does not match the current draft"):
        store.resume(session_id, review(third, action="accept", report_pdf_sha256=first.interrupt.report.pdf))
    final = store.resume(session_id, review(third, action="accept", report_pdf_sha256=third.interrupt.report.pdf))
    assert final.status == "finalized"
    assert final.checkpoint.demo
    assert final.checkpoint.acceptance.pdf == third.interrupt.report.pdf
    assert SessionStore(tmp_path).inspect(session_id) == final

    accepted_pdf = store.artifact(session_id, 5, "pdf")
    child = store.amend(session_id, ReviewSubmission(
        expected_revision=5, interrupt_id=f"amend-{final.checkpoint.acceptance.pdf}",
        report_pdf_sha256=final.checkpoint.acceptance.pdf, submission_id=uuid4(),
        actor="Engineer", action="revise", reason="Update project risk after acceptance.",
        changes={"engineer_risks": ["Field access confirmed. Review traffic control."]},
    ))
    assert child.status == "awaiting_review"
    assert child.checkpoint.revision == 6
    assert child.checkpoint.prior_acceptances == [final.checkpoint.acceptance]
    assert store.artifact(session_id, 5, "pdf") == accepted_pdf


def test_all_specified_nodes_are_registered(tmp_path):
    from pge_agent.storage import RunStore

    assert set(forecast_graph.build_graph(RunStore(tmp_path)).nodes) == {
        f"N{number:02d}" for number in range(1, 22)
    }


@pytest.mark.parametrize("repeat, expected_attempts", [(True, 1), (False, 3)])
def test_proposal_repair_stops_on_repeat_or_two_retries(tmp_path, monkeypatch, repeat, expected_attempts):
    from pge_agent.contracts.group2 import Finding, Verdict
    from pge_agent.orchestration import scheduling
    from pge_agent.planning.planner import offline_proposal
    from pge_agent.providers.demo.group2 import DemoEngineeringProvider
    from pge_agent.providers.group2.client import EngineeringClient

    class RepairDemo(DemoEngineeringProvider):
        def validate_forecast(self, request):
            return self._result(
                "validate_forecast", request, Verdict(feasibility="unknown"),
                findings=[Finding(
                    id="repair", rule_id="synthetic:repair", kind="invalid_proposal", severity="blocker",
                    message="Synthetic proposal needs repair.", recoverable_by_agent=True,
                )],
            )

    def propose(checkpoint, *, repair):
        offline = offline_proposal(checkpoint)
        if repair and not repeat:
            offline = offline.model_copy(update={"rationale": f"Repair {len(checkpoint.planning_attempts)}"})
        return offline, "offline", "f" * 64, True

    monkeypatch.setattr(scheduling, "propose", propose)
    store = SessionStore(tmp_path, engineering=EngineeringClient(RepairDemo(), allow_demo=True))
    initial = store.start(ProjectRecord(project_type="T-Line"), as_of=date(2026, 12, 6), demo=True)
    review = store.resume(initial.checkpoint.session_id, submission_for(initial, affected_locations=2))
    assert review.status == "awaiting_review"
    assert not review.interrupt.acceptance_allowed
    assert len(review.checkpoint.planning_attempts) == expected_attempts
    assert review.checkpoint.planning_stalled is repeat
