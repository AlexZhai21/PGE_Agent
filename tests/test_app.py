from pathlib import Path
from streamlit.testing.v1 import AppTest


def click(app,label):
    next(b for b in app.button if b.label==label).click()
    return app.run(timeout=30)


def test_web_workflow_and_reload(tmp_path,monkeypatch):
    monkeypatch.setenv("PGE_AGENT_DATA_DIR",str(tmp_path))
    app=AppTest.from_file(str(Path(__file__).parents[1]/"app.py"))
    app.run(timeout=30)
    assert not app.exception
    click(app,"Load demonstration")
    assert not app.exception
    click(app,"Generate and save report")
    assert not app.exception
    assert app.session_state.current
    first=app.session_state.current
    next(t for t in app.text_input if t.label=="Structures").set_value("11")
    click(app,"Save reviewed inputs")
    assert not app.exception
    click(app,"Generate and save report")
    assert not app.exception
    assert app.session_state.current!=first
    from pge_agent.storage import RunStore
    latest=RunStore(tmp_path).get(app.session_state.current)
    assert latest.forecast.hours.total is None
    assert latest.parent_run_id==first
    reloaded=AppTest.from_file(str(Path(__file__).parents[1]/"app.py")).run(timeout=30)
    click(reloaded,"Open saved run")
    assert not reloaded.exception
    assert reloaded.session_state.current==latest.run_id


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
