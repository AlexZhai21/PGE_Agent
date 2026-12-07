import json
from importlib.metadata import EntryPoints
from pathlib import Path

import pytest
from pydantic import ValidationError

from pge_agent.contracts.group1 import HistoricalContextV2
from pge_agent.models import ProjectRecord, fingerprint
from pge_agent.providers import group1
from pge_agent.reporting import render_report
from pge_agent.storage import RunStore
from pge_agent.workflow import generate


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


def test_legacy_json_and_saved_run_remain_readable(tmp_path):
    request = ProjectRecord.model_validate_json((EXAMPLES / "synthetic-project.json").read_bytes())
    retriever = group1.JsonRetriever((EXAMPLES / "synthetic-history.json").read_text())
    run = generate(request, retriever=retriever, allow_demo=True)
    store = RunStore(tmp_path)
    store.save(run)
    assert store.get(run.run_id).history.schema_version == "1.0"
    assert store.get(run.run_id).history == run.history


@pytest.mark.parametrize("status", ["available", "partial"])
def test_installed_provider_retains_qc_scope_and_provenance(status, tmp_path, monkeypatch):
    request = project().model_copy(update={"affected_locations": 42})
    payload = example("demo")
    payload.update(status=status, input_fingerprint=fingerprint(request))
    payload["comparables"][0]["basis"] = "actual"
    payload["evidence"][0]["origin"] = "historical"

    class Provider:
        def retrieve(self, reviewed_project):
            assert reviewed_project == request
            return HistoricalContextV2.model_validate(payload)

    class Entry:
        def load(self):
            return Provider

    def discover(*, group, name):
        assert (group, name) == ("pge_agent.historical_retrievers", "group1")
        return [Entry()]

    monkeypatch.setattr(group1, "entry_points", discover)
    run = generate(request)
    assert not run.validation_errors and not run.demo
    assert run.history.status == status
    assert run.forecast.hours.total == 504
    assert not run.forecast.hours.phases
    assert "Hours (qc only): 60" in render_report(run)
    store = RunStore(tmp_path)
    store.save(run)
    restored = store.get(run.run_id)
    assert restored.history == run.history
    assert restored.history.phase_distribution.labor_scope == "qc_only"
    assert restored.evidence[0].source_ref == payload["evidence"][0]["source_ref"]
    assert restored.history.comparables[0].elapsed_duration_workdays == 5


def test_absent_history_and_stale_history_preserve_baseline(monkeypatch):
    monkeypatch.setattr(group1, "entry_points", lambda **kwargs: EntryPoints(()))
    request = project().model_copy(update={"affected_locations": 42})
    unavailable = generate(request)
    assert unavailable.history.status == "unavailable"
    assert unavailable.forecast.hours.total == 504
    assert not unavailable.validation_errors
    stale = generate(request, retriever=group1.JsonRetriever(json.dumps(example("available"))))
    assert stale.history.status == "unavailable"
    assert stale.forecast.hours.total == 504
    assert any("different inputs" in error for error in stale.validation_errors)


def test_demo_response_is_blocked_before_forecast():
    class Forecaster:
        def forecast(self, project, history):
            pytest.fail("Synthetic history reached the normal forecast")

    with pytest.raises(ValueError, match="explicit demo"):
        generate(project(), retriever=group1.JsonRetriever(json.dumps(example("demo"))), forecaster=Forecaster())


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
