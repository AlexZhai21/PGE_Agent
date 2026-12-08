import json
from importlib.metadata import EntryPoints
from pathlib import Path

import pytest
from pydantic import ValidationError

from pge_agent.contracts.group1 import HistoricalContextV2
from pge_agent.models import ProjectRecord, fingerprint
from pge_agent.providers import group1
from pge_agent.application.sessions import Sessions


EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def project():
    return ProjectRecord.model_validate_json((EXAMPLES / "manual-project.json").read_bytes())


def example(name):
    return json.loads((EXAMPLES / "group1" / f"{name}.json").read_text())


@pytest.mark.parametrize("status", ["available", "demo", "unavailable"])
def test_json_examples_match_published_request(status):
    history = group1.JsonRetriever(json.dumps(example(status))).retrieve(project())
    assert isinstance(history, HistoricalContextV2)
    assert history.input_fingerprint == fingerprint(project())
    assert history.status == status


def test_unavailable_and_stale_results(tmp_path, monkeypatch):
    monkeypatch.setattr(group1, "entry_points", lambda **kwargs: EntryPoints(()))
    session = Sessions(tmp_path, "unused")
    request = project().model_copy(update={"affected_locations": 42})
    assert session.history(request)["status"] == "unavailable"
    session.retriever = group1.JsonRetriever(json.dumps(example("available")))
    assert session.history(request)["status"] == "unavailable"
    session.retriever = group1.JsonRetriever(json.dumps(example("demo")))
    assert session.history(project())["status"] == "unavailable"


@pytest.mark.parametrize(("field", "value"), [
    ("status", "available"),                    # Synthetic observations in a real response
    ("status", "unavailable"),                  # Observations while retrieval is unavailable
    ("evidence", []),                          # Unresolved references
    ("schema_version", "3.0"),                  # Unknown wire version
])
def test_invalid_response_is_rejected(field, value):
    payload = example("demo")
    payload[field] = value
    with pytest.raises(ValidationError):
        group1.validate_history(project(), payload)


def test_rejects_excess_comparables_and_unsupported_duration():
    payload = example("demo")
    row = payload["comparables"][0]
    payload["comparables"] = [dict(row, project_id=str(i)) for i in range(4)]
    with pytest.raises(ValidationError):
        group1.validate_history(project(), payload)
    payload["comparables"] = [dict(row, observed_start=None)]
    with pytest.raises(ValidationError, match="observed start"):
        group1.validate_history(project(), payload)


def test_phase_mix_must_reconcile_and_resolve_its_own_evidence():
    payload = example("demo")
    mix = payload["phase_distribution"]
    mix["shares"]["30%"] = 0.1
    with pytest.raises(ValidationError, match="sum to one"):
        group1.validate_history(project(), payload)
    mix["complete"] = False
    mix["evidence_ids"] = ["unknown-source"]
    with pytest.raises(ValidationError, match="Unresolved"):
        group1.validate_history(project(), payload)
