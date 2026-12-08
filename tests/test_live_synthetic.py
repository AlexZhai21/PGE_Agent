"""Explicitly opted-in live browser check using only the bundled synthetic AA."""

from hashlib import sha256
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
from threading import Thread

import pymupdf
import pytest
from playwright.sync_api import expect, sync_playwright

from pge_agent.application.conversation import ForecastConversation
from pge_agent.application.sessions import Sessions
from pge_agent.web import Workspace


@pytest.mark.skipif(
    os.getenv("PGE_TEST_LIVE_SYNTHETIC") != "1",
    reason="Live synthetic API check is opt-in",
)
def test_live_synthetic_forecast(tmp_path, rulebook):
    aa = Path(__file__).parent / "fixtures/summit-crossing-synthetic-aa.pdf"
    model = ForecastConversation.configured()
    assert model, "Configure the synthetic OpenAI project credential."
    store = Sessions(tmp_path, rulebook, conversation=model)
    with ThreadingHTTPServer(("127.0.0.1", 0), Workspace) as server:
        server.store = store
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with sync_playwright() as playwright:
                installed = (
                    Path(os.getenv("ProgramFiles", ""))
                    / "Google/Chrome/Application/chrome.exe"
                )
                browser = playwright.chromium.launch(
                    executable_path=os.getenv("PGE_TEST_BROWSER")
                    or (str(installed) if installed.is_file() else None)
                )
                page = browser.new_page()
                page.set_default_timeout(180000)
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.get_by_label("Choose AA PDF").set_input_files(aa)
                page.get_by_label("This AA is synthetic", exact=False).check()
                page.get_by_role("button", name="Send", exact=True).click()
                page.get_by_text(
                    "Material scope and available staff (optional)"
                ).click()
                page.get_by_label(
                    "This is the complete long-lead material scope."
                ).check()
                page.get_by_role("button", name="Confirm and create forecast").click()
                page.get_by_role("link", name="Open PDF").wait_for()
                key = store.list()[0]["id"]
                original = store.binary(key, 2)
                initial = store.get(key)
                assert initial["context"]["hours"]["total"] == 192
                assert "No conductor is replaced." in initial["project"]["scope"]
                proposal = initial["plan"]["proposal"]
                assert all(
                    t.get("activity") != "conductor assessment"
                    for t in proposal["tasks"]
                )
                schedule = initial["plan"]["schedule"]
                assert {p["phase"] for p in proposal["design_timing"]} == {"30%", "60%"}
                assert all(p["rationale"] for p in proposal["design_timing"])
                assert "continuous_schedule" in initial["plan"]["timing_input"]
                assert all(
                    r["source"] in {"AA", "Calculation"}
                    for r in schedule["risk_register"]
                )
                assert any(
                    r.get("rule") == "Engineering release path"
                    for r in schedule["risk_register"]
                )
                assert (
                    initial["plan"]["prompts"]["planner"]
                    and initial["plan"]["prompts"]["report_writer"]
                )
                assert (
                    schedule["phases"]["30%"]["finish"]
                    <= schedule["phases"]["60%"]["finish"]
                    <= schedule["forecast_ifc"]
                )
                page.get_by_label("Message", exact=True).fill(
                    "Please change the affected location count to 19."
                )
                page.get_by_role("button", name="Send", exact=True).click()
                page.get_by_role("button", name="Apply and recalculate").click()
                expect(page.get_by_label("Forecast revision")).to_have_value(
                    "3", timeout=180000
                )
                revised = store.get(key)
                assert revised["plan"]["mode"].startswith("OpenAI"), revised["plan"][
                    "attempts"
                ]
                assert not revised["plan"]["schedule"]["findings"], revised["plan"][
                    "schedule"
                ]["findings"]
                page.get_by_role("button", name="Approve this PDF").click()
                page.get_by_text("Approved · Revision 3", exact=True).wait_for()
                with page.expect_download() as download:
                    page.get_by_role("link", name="Download").click()
                path = tmp_path / "approved-forecast.pdf"
                download.value.save_as(path)
                view = store.get(key)
                assert view["plan"]["mode"].startswith("OpenAI") and view["plan"].get(
                    "summary"
                )
                assert view["context"]["hours"]["total"] == 228
                material = view["context"]["materials"][0]
                assert (
                    material["lead_weeks"] == 72 and material["status"] == "conditional"
                )
                assert (
                    sha256(path.read_bytes()).hexdigest()
                    == view["accepted"]["pdf_hash"]
                )
                with pymupdf.open(path) as document:
                    report = " ".join(p.get_text() for p in document)
                    for value in (
                        "228",
                        material["formal_order_by"],
                        view["plan"]["schedule"]["forecast_ifc"],
                    ):
                        assert value in report
                assert (
                    store.binary(key, 2) == original and original != path.read_bytes()
                )
                browser.close()
        finally:
            server.shutdown()
            worker.join()
