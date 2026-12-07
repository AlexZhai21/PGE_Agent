from pathlib import Path
from streamlit.testing.v1 import AppTest


def click(app,label):
    next(b for b in app.button if b.label==label).click()
    return app.run(timeout=30)


def test_web_workflow_and_reload(tmp_path,monkeypatch):
    monkeypatch.setenv("PGE_AGENT_DATA_DIR",str(tmp_path))
    from pge_agent.models import ProjectRecord
    from pge_agent.storage import RunStore
    from pge_agent.workflow import generate
    store = RunStore(tmp_path)
    saved = generate(ProjectRecord(project_name="Existing report"))
    store.save(saved)
    app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py")).run(timeout=30)
    assert not app.exception
    assert any(item.label == "Earlier report" for item in app.selectbox)
    assert any(item.label == "Start forecast session" for item in app.button)
    assert not any(item.label == "Generate and save report" for item in app.button)
    assert store.get(saved.run_id) == saved


def test_forecast_confirmation_reopens_in_a_new_streamlit_session(tmp_path, monkeypatch):
    from datetime import date

    monkeypatch.setenv("PGE_AGENT_DATA_DIR", str(tmp_path))
    app_path = str(Path(__file__).parents[1] / "app.py")
    app = AppTest.from_file(app_path).run(timeout=30)
    click(app, "Start forecast session")
    assert not app.exception
    session_id = app.session_state.forecast_session_id

    reopened = AppTest.from_file(app_path).run(timeout=30)
    next(field for field in reopened.text_input if field.label == "Saved forecast session ID").set_value(session_id)
    click(reopened, "Reopen forecast session")
    next(field for field in reopened.text_input if field.label == "Confirming engineer").set_value("Test engineer")
    next(field for field in reopened.date_input if field.label == "Current construction start").set_value(date(2027, 10, 15))
    next(field for field in reopened.number_input if field.label == "Affected locations").set_value(42)
    next(field for field in reopened.selectbox if field.label == "Project type").set_value("Transmission line")
    click(reopened, "Save forecast confirmation")
    assert any("Confirm both values" in error.value for error in reopened.error)
    next(field for field in reopened.checkbox if field.label.startswith("I confirm")).check()
    click(reopened, "Save forecast confirmation")
    assert not reopened.exception
    assert any("affected locations confirmed" in status.value for status in reopened.success)
    next(field for field in reopened.text_input if field.label == "Forecast reviewer").set_value("Test engineer")
    click(reopened, "Preview forecast changes")
    assert not reopened.exception and not reopened.error
    assert any("No forecast inputs changed" in info.value for info in reopened.info)
    next(field for field in reopened.selectbox if field.label == "Forecast work type").select("distribution")
    next(field for field in reopened.checkbox if field.label == "I confirm any changed work type.").check()
    next(field for field in reopened.text_input if field.label == "Reason for the forecast changes").set_value("Confirmed work type")
    click(reopened, "Submit changes and reforecast")
    assert not reopened.exception and not reopened.error
    from pge_agent.orchestration.sessions import SessionStore
    store = SessionStore(tmp_path)
    view = store.inspect(session_id)
    assert view.checkpoint.revision == 3 and view.checkpoint.results.hours.data.expected == 672
    import json
    from pge_agent.orchestration.ui import output_changes
    drafts = [json.loads(store.artifact(session_id, rev, "json")) for rev in (2, 3)]
    assert {"Output": "hours.data.expected", "Before": "504.0", "After": "672.0"} in output_changes(*drafts)
