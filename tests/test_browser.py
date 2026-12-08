"""Walk the actual React controls and inspect the downloaded PDF."""

from pathlib import Path
from threading import Thread
import os
import sys

import pymupdf
import pytest
from playwright.sync_api import sync_playwright, expect
from http.server import ThreadingHTTPServer
from pge_agent.application.sessions import Sessions
from pge_agent.web import Workspace
from test_forecast import AA, ROOT


def test_upload_to_approved_download(tmp_path, rulebook, monkeypatch):
    if not (ROOT / "frontend/dist/index.html").exists():
        pytest.skip("Build the frontend before running the browser walkthrough.")
    monkeypatch.delenv("PGE_LOCAL_MODEL", raising=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Workspace)
    server.store = Sessions(tmp_path, rulebook)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            chrome = os.getenv("PGE_TEST_BROWSER")
            system_chrome = (
                Path(os.getenv("ProgramFiles", ""))
                / "Google/Chrome/Application/chrome.exe"
            )
            if not chrome and sys.platform == "win32" and system_chrome.is_file():
                chrome = str(system_chrome)
            browser = playwright.chromium.launch(executable_path=chrome)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.get_by_label("Choose AA PDF").set_input_files(AA)
            page.get_by_role("button", name="Send", exact=True).click()
            expect(page.get_by_text("110 circuit structures")).to_be_visible()
            expect(page.get_by_label("Affected locations", exact=True)).to_have_value(
                "42"
            )
            page.get_by_role("button", name="Confirm and create forecast").click()
            expect(
                page.get_by_text("Estimated engineering effort: 504 hours", exact=False)
            ).to_be_visible()
            expect(page.get_by_role("link", name="Open PDF")).to_be_visible()
            expect(
                page.get_by_role("button", name="Continue to planning")
            ).to_have_count(0)
            page.get_by_role("button", name="Developer mode").click()
            page.get_by_text("Exact saved planner input").click()
            expect(page.locator(".inspector pre")).to_contain_text('"baseline": 504')
            page.get_by_role("button", name="Developer mode").click()

            def chat(text):
                page.get_by_label("Message", exact=True).fill(text)
                page.get_by_role("button", name="Send", exact=True).click()

            chat("Change affected locations to 45")
            expect(page.get_by_label("Forecast revision")).to_have_value("3")
            page.reload()
            expect(
                page.get_by_text("Estimated engineering effort: 540 hours", exact=False)
            ).to_be_visible()
            expect(page.get_by_role("link", name="Open PDF")).to_be_visible()
            page.get_by_role("button", name="Review inputs").click()
            editor = page.locator(".editor")
            choice = editor.get_by_role("group", name="Use contracted engineering?")
            choice.get_by_role("radio", name="Yes").check()
            expect(choice.get_by_role("radio", name="Yes")).to_be_checked()
            choice.get_by_role("radio", name="No").check()
            editor.get_by_text("Preferred design timing", exact=True).click()
            editor.get_by_label("30% scheduling preference").select_option("continue")
            editor.get_by_text("Materials and procurement", exact=True).click()
            editor.get_by_label("supplier", exact=True).fill("Southwire")
            editor.get_by_label("specification", exact=True).fill("795 ACSS")
            editor.get_by_label("I have reviewed the required material scope.").check()
            editor.get_by_label("Procurement status").select_option("not ordered")
            editor.get_by_label("Commitment or verification source").fill(
                "Synthetic engineer confirmation"
            )
            editor.get_by_role("button", name="Save and recalculate").click()
            expect(page.get_by_text("Initiate by", exact=False).first).to_be_visible()
            page.get_by_role("button", name="Review inputs").click()
            editor.get_by_label("Procurement status").select_option("ordered")
            editor.get_by_label("Verified on-site delivery").fill("2027-01-01")
            editor.get_by_label("Commitment or verification source").fill(
                "Synthetic supplier confirmation"
            )
            editor.get_by_role("button", name="Save and recalculate").click()
            expect(page.get_by_role("link", name="Open PDF")).to_be_visible()
            expect(page.get_by_role("link", name="Open PDF")).to_be_visible()
            page.get_by_role("button", name="Review inputs").click()
            editor.get_by_text("Schedule, workload and risks", exact=True).click()
            editor.get_by_label("Available engineers").fill("2")
            editor.get_by_label("Available reviewers").fill("1")
            editor.get_by_role("button", name="Confirm no holiday exclusions").click()
            for name, hours in [
                ("Scope, field walkdown and close comments", 280),
                ("Refine design and prepare job estimate", 160),
                ("Independent final QC and release review", 100),
            ]:
                editor.get_by_label(name + " (reviewed hours)").fill(str(hours))
            editor.get_by_role("button", name="Save and recalculate").click()
            page.get_by_role("button", name="Approve this PDF").click()
            expect(
                page.get_by_text("Approved · Revision 6", exact=True)
            ).to_be_visible()
            with page.expect_download() as downloaded:
                page.get_by_role("link", name="Download", exact=True).click()
            dest = tmp_path / "approved.pdf"
            downloaded.value.save_as(dest)
            with pymupdf.open(dest) as pdf:
                text = " ".join(p.get_text() for p in pdf)
                assert "540" in text and "8. Assumptions and Source Basis" in text
            page.get_by_label("Forecast revision").select_option("2")
            expect(
                page.get_by_text("Estimated engineering effort: 504 hours", exact=False)
            ).to_be_visible()
            # Choose the funded branch of a different AA and verify what actually reaches review.
            page.get_by_role("button", name="New forecast").click()
            with pymupdf.open() as upload:
                upload.new_page().insert_text(
                    (40, 60),
                    "\n".join(
                        [
                            "Alternative A",
                            "Long-lead material: Anchor assemblies",
                            "Affected locations: 18",
                            "Alternative B",
                            "Long-lead material: Wood H-frames",
                            "Affected locations: 9",
                            "Construction start: 2032-11-04",
                        ]
                    ),
                    fontsize=10,
                )
                page.get_by_label("Choose AA PDF").set_input_files(
                    dict(
                        name="island-options.pdf",
                        mimeType="application/pdf",
                        buffer=upload.tobytes(),
                    )
                )
            page.get_by_role("button", name="Send", exact=True).click()
            expect(page.get_by_label("Affected locations", exact=True)).to_have_value(
                ""
            )
            page.get_by_label("Project work type").fill("Island crossing")
            page.get_by_label(
                "I confirm this forecast covers transmission-line work."
            ).check()
            page.get_by_label("Affected locations", exact=True).fill("18")
            page.get_by_label("Construction start", exact=True).fill("2032-11-04")
            page.get_by_role(
                "checkbox", name="Materials · Anchor assemblies", exact=False
            ).check()
            page.get_by_role("button", name="Confirm and create forecast").click()
            expect(
                page.get_by_text("Estimated engineering effort: 216 hours", exact=False)
            ).to_be_visible()
            page.get_by_text("See calculations and refine inputs").click()
            page.get_by_text("Engineering basis and deadlines").click()
            expect(
                page.get_by_label("Engineering basis and deadlines").get_by_text(
                    "Anchor assemblies", exact=True
                )
            ).to_be_visible()
            expect(
                page.get_by_label("Engineering basis and deadlines").get_by_text(
                    "Wood H-frames", exact=True
                )
            ).to_have_count(0)
            page.get_by_text("Refine the workload", exact=True).click()
            page.get_by_label(
                "Confirmed work type for all 18 affected locations"
            ).select_option("distribution_fiber")
            expect(page.locator(".message.assistant").last).to_contain_text("360 hours")
            page.get_by_text("See calculations and refine inputs").click()
            page.get_by_role("button", name="No conductor assessment needed").click()
            expect(page.get_by_label("Forecast revision")).to_have_value("4")
            page.get_by_text("See calculations and refine inputs").click()
            page.get_by_text(
                "Update procurement for Anchor assemblies", exact=True
            ).click()
            page.get_by_label("Verified site delivery date").fill("2032-11-04")
            page.get_by_label("Verification source", exact=True).fill(
                "Synthetic delivery confirmation"
            )
            page.get_by_role("button", name="Recheck delivery").click()
            expect(page.locator(".message.assistant").last).to_contain_text(
                "210 days late"
            )
            expect(
                page.get_by_role("button", name="Continue to planning")
            ).to_have_count(0)
            page.get_by_text(
                "Update procurement for Anchor assemblies", exact=True
            ).click()
            page.get_by_label("Verified site delivery date").fill("2032-01-09")
            page.get_by_role("button", name="Recheck delivery").click()
            expect(page.get_by_role("link", name="Open PDF")).to_be_visible()
            page.reload()
            page.get_by_text("See calculations and refine inputs").click()
            page.get_by_text("Engineering basis and deadlines").click()
            expect(
                page.get_by_text("Verified delivery 2032-01-09", exact=False)
            ).to_be_visible()
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
