import io
import json
from datetime import date

import pytest

from pge_agent.contracts.group2 import EngineeringProject
from pge_agent.orchestration.sessions import SessionStore
from pge_agent.orchestration.state import ConfirmationSubmission
from pge_agent.planning import planner


@pytest.fixture
def checkpoint(tmp_path, monkeypatch):
    # Exercise the normal graph path to assemble a checked context.
    from uuid import uuid4

    monkeypatch.delenv("PGE_PLANNER_API_KEY", raising=False)
    store = SessionStore(tmp_path)
    view = store.start(EngineeringProject(project_type="Transmission line"), as_of=date(2026, 12, 6))
    return store.resume(view.checkpoint.session_id, ConfirmationSubmission(
        submission_id=uuid4(), expected_revision=1, interrupt_id=view.interrupt.interrupt_id,
        actor="Engineer", construction_start=date(2027, 11, 15), affected_locations=42,
    )).checkpoint


@pytest.mark.parametrize("mode", ["valid", "evidence", "malformed", "timeout"])
def test_model_response_checked_before_use(mode, checkpoint, monkeypatch):
    monkeypatch.setenv("PGE_PLANNER_API_KEY", "test-token")
    monkeypatch.setenv("PGE_PLANNER_URL", "https://planner.example.invalid/v1/chat/completions")
    monkeypatch.setenv("PGE_PLANNER_MODEL", "test-model")
    data = planner.offline_proposal(checkpoint).model_dump(mode="json")
    if mode == "evidence":
        data["evidence_ids"] = ["no-such-evidence"]

    def mock_request(request, timeout):
        assert timeout == 15
        assert request.get_method() == "POST"
        if mode == "timeout":
            raise TimeoutError
        content = "{" if mode == "malformed" else json.dumps(data)
        return io.BytesIO(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

    monkeypatch.setattr(planner, "urlopen", mock_request)
    _, name, version, fallback = planner.propose(checkpoint)
    assert len(version) == 64
    assert fallback == (mode != "valid")
    assert name == ("test-model" if mode == "valid" else "offline")
