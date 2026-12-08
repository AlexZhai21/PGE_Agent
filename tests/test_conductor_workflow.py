from datetime import date
from pathlib import Path
from threading import Thread
from http.server import ThreadingHTTPServer
import json
import os

import pymupdf
import pytest
from playwright.sync_api import expect, sync_playwright

from pge_agent.application.sessions import Sessions
from pge_agent.engineering.conductor import evaluate
from pge_agent.engineering.inputs import ForecastProject
from pge_agent.engineering.references import load_reference
from pge_agent.web import Workspace
from test_forecast import ROOT


def synthetic_aa(extra=()):
    lines = [
        "Project Name: Synthetic conductor review",
        "Project Type: T-Line reconductoring",
        "Affected locations: 42",
        "Line miles: 1.38",
        "Construction Start: 2034-11-18",
        "Long-lead material: Conductor",
        "Specified conductor: 795 ACSS",
        "Conductor supplier: Southwire",
        "Required summer rating: 1350 amps",
        "Candidate conductor: 529/71 ACCC",
        "Longest span: 2,100 ft",
        "Maximum structure height: 180 ft",
        "Existing foundations in good health: 82%",
        *extra,
    ]
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((45, 60), "\n".join(lines), fontsize=10)
        return pdf.tobytes()


def test_aa_conflicts_and_unknown_season(tmp_path, rulebook):
    sessions = Sessions(tmp_path, rulebook)
    view = sessions.upload(
        synthetic_aa(["Longest span: 1,700 ft"]), "synthetic.pdf", date(2026, 12, 8)
    )
    view = sessions.revise(
        view["id"],
        1,
        "confirm",
        dict(construction_start="2034-11-18", affected_locations=42),
    )
    assessment = view["context"]["conductor"]
    assert (
        "19" not in assessment["answers"] and "19" in assessment["conflicting_answers"]
    )
    assert any("conductor.answer.19" in w for w in view["warnings"])
    assert assessment["answers"]["12"] == "yes"
    assert assessment["answers"]["20"] == "no"
    assert assessment["answers"]["16"] == "na"
    assert assessment["evidence"]["12"][0]["page"] == 1
    assert view["context"]["materials"][0]["lead_weeks"] == 85
    p = ForecastProject(conductor=dict(amps=1350, options=[dict(name="529/71 ACCC")]))
    a = evaluate(p, load_reference(rulebook)["conductor"])
    assert a["rating_matches"] == [] and a["candidates"][0]["eligible"] is None


def test_conductor_approval_in_browser(tmp_path, rulebook, monkeypatch):
    monkeypatch.delenv("PGE_LOCAL_MODEL", raising=False)
    if not (ROOT / "frontend/dist/index.html").exists():
        pytest.skip("Build the React application before browser testing.")
    store = Sessions(tmp_path, rulebook)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Workspace)
    server.store = store
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as pw:
            system_chrome = (
                Path(os.getenv("ProgramFiles", ""))
                / "Google/Chrome/Application/chrome.exe"
            )
            browser = pw.chromium.launch(
                executable_path=os.getenv("PGE_TEST_BROWSER")
                or (str(system_chrome) if system_chrome.is_file() else None)
            )
            page = browser.new_page(viewport={"width": 1440, "height": 1050})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{server.server_port}")
            page.get_by_label("Choose AA PDF").set_input_files(
                {
                    "name": "synthetic-wire.pdf",
                    "mimeType": "application/pdf",
                    "buffer": synthetic_aa(),
                }
            )
            page.get_by_role("button", name="Send", exact=True).click()
            page.get_by_role("button", name="Confirm and create forecast").click()
            expect(
                page.get_by_role("link", name="Open PDF")
            ).to_be_visible()

            def editor():
                page.get_by_role("button", name="Review inputs").click()
                form = page.locator(".editor")
                form.get_by_text("Conductor assessment", exact=True).click()
                return form

            def saved_context():
                page.get_by_role("button", name="Developer mode").click()
                details = (
                    page.locator(".inspector details")
                    .filter(
                        has=page.locator(
                            "summary", has_text="Exact saved planner input"
                        )
                    )
                    .last
                )
                if not details.locator("pre").is_visible():
                    details.locator("summary").click()
                context = json.loads(details.locator("pre").inner_text())
                page.get_by_role("button", name="Developer mode").click()
                return context

            original = saved_context()
            assert original["project"]["conductor"]["season"] == "summer"
            assert original["conductor"]["answers"]["19"] == "yes"
            assert original["conductor"]["screen"] == "pending"
            form = editor()
            expect(form.get_by_label("Required amps")).to_have_value("1350")
            expect(form.get_by_label("Baseline conductor material")).to_have_value(
                "Conductor"
            )
            form.get_by_text("Materials and procurement", exact=True).click()
            baseline = form.get_by_role("group", name="Conductor", exact=True)
            baseline.get_by_label("Procurement status").select_option("reserved")
            baseline.get_by_label("Verified on-site delivery").fill("2033-01-20")
            baseline.get_by_label("Commitment or verification source").fill(
                "Synthetic reservation for 795 ACSS only"
            )
            form.get_by_label(
                original["rules"]["conductor"]["prescreen"]
            ).select_option("no")
            for q in original["rules"]["conductor"]["questions"]:
                if str(q["row"]) in original["conductor"]["missing_questions"]:
                    form.get_by_label(
                        q["question"].strip().split("?")[0], exact=False
                    ).select_option("yes")
            form.get_by_text("Structure quantities and other costs").click()
            form.get_by_label("Use the workbook geometry", exact=False).check()
            form.get_by_role("button", name="Confirm no structure work").click()
            for k in (
                "hardware",
                "conductor removal",
                "foundation removal",
                "construction",
                "right of way",
                "other",
                "contracting",
            ):
                form.get_by_label(k + " ($)", exact=True).fill("0")
            form.get_by_role("button", name="Save and recalculate").click()
            expect(
                page.get_by_text("Recommended conductor · 529/71 ACCC", exact=True)
            ).to_be_visible()
            before = saved_context()
            assert before["materials"][0]["specification"] == "795 ACSS"
            assert before["materials"][0]["confirmed_delivery"] == "2033-01-20"
            assert (
                before["hours"]["total"] == 504
                and before["conductor"]["selected"] is None
            )

            form = editor()
            approval = form.get_by_role("group", name="Approve a conductor change")
            approval.get_by_label("Assessed option").select_option("529/71 ACCC")
            approval.get_by_label("supplier", exact=True).fill("Synthetic supplier")
            approval.get_by_label("Locations requiring advanced conductor review").fill(
                "3"
            )
            approval.get_by_label("Reviewed hours per applicable location").fill("2")
            approval.get_by_label("Engineering basis for conductor hours").fill(
                "Synthetic reviewed scope: three applicable locations."
            )
            approval.get_by_role("button", name="Approve this specification").click()
            expect(
                page.get_by_text("Estimated engineering effort: 510 hours", exact=False)
            ).to_be_visible()
            after = saved_context()
            assert (
                after["revision"] == 4
                and after["conductor"]["selected"] == "529/71 ACCC"
            )
            assert (
                len(after["materials"]) == 1
                and after["materials"][0]["specification"] == "529/71 ACCC"
            )
            assert (
                after["materials"][0]["lead_weeks"] is None
                and after["materials"][0]["status"] == "unknown"
            )
            assert (
                after["materials"][0]["confirmed_delivery"] is None
                and not after["materials"][0]["evidence"]
            )
            assert after["hours"]["baseline"] == 504 and after["hours"]["total"] == 510
            assert after["guardrails"]["standards_review_before_final_qc"]
            assert (
                after["guardrails"]["milestones"] == before["guardrails"]["milestones"]
            )
            expect(page.get_by_role("link", name="Open PDF")).to_be_visible()

            page.get_by_label("Forecast revision").select_option("3")
            expect(
                page.get_by_role("button", name="Return to current revision")
            ).to_be_visible()
            page.reload()
            expect(page.get_by_label("Forecast revision")).to_have_value("3")
            assert saved_context() == before
            page.get_by_role("button", name="Return to current revision").click()
            assert saved_context() == after
            assert not errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
