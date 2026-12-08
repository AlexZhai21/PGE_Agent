"""Independently authored AAs exercise the same workflow with different project evidence."""

from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
import json

import pymupdf
import pytest

from pge_agent.application.sessions import Sessions
from pge_agent.engineering.conductor import COST_FIELDS, evaluate
from pge_agent.engineering.inputs import ForecastProject
from pge_agent.engineering.references import load_reference


def pdf(*pages):
    with pymupdf.open() as doc:
        for content in pages:
            page = doc.new_page()
            for n, row in enumerate(content):
                for col, cell in enumerate(row if isinstance(row, tuple) else (row,)):
                    page.insert_text((30 + col * 160, 50 + n * 17), cell, fontsize=9)
        return doc.tobytes()


def confirm(store, view, **overrides):
    p = view["project"]
    values = {k: p[k] for k in ("construction_start", "affected_locations")}
    return store.revise(view["id"], view["revision"], "confirm", values | overrides)


@pytest.fixture
def store(tmp_path, rulebook, monkeypatch):
    monkeypatch.delenv("PGE_INTAKE_MODEL_URL", raising=False)
    monkeypatch.delenv("PGE_INTAKE_MODEL", raising=False)
    return Sessions(tmp_path, rulebook)


@pytest.mark.parametrize(
    "heading", ["Scope of work", "B) Full project scope", "2. Work scope:"]
)
def test_merged_reader_retains_the_whole_scope_and_exclusions(
    store, monkeypatch, heading
):
    from pge_agent.intake_model import cited_fact

    short = "Replace vibration dampers on the crossing."
    exclusion = (
        "Keep the existing wire and provide engineering support during construction."
    )

    def reader(document, *args):
        fact = cited_fact(
            document,
            document.pages[0],
            {"field": "scope", "literal": short, "quote": short},
        )
        return [fact], [], "Combined synthetic readers"

    monkeypatch.setattr("pge_agent.application.sessions.extract_local", reader)
    view = store.upload(
        pdf(
            [
                heading,
                short,
                exclusion,
                "Procurement",
                "Issue purchase requests separately.",
            ]
        ),
        "crossing.pdf",
    )
    assert short in view["project"]["scope"] and exclusion in view["project"]["scope"]
    assert "purchase" not in view["project"]["scope"]
    assert not any(
        "Conflicting AA values for scope" in warning for warning in view["warnings"]
    )
    assert any(
        e["field"] == "scope" and exclusion in e["original_text"] and e["page"] == 1
        for e in view["facts"]
    )


def test_minimal_intake_and_project_wide_scope_revision(store):
    v = store.upload(
        pdf(["Transmission line field review", "Total circuit structures: 81"]),
        "ridge.pdf",
        date(2030, 3, 7),
    )
    assert v["project"]["affected_locations"] is None
    with pytest.raises(ValueError):
        confirm(store, v, transmission_scope_confirmed=True)
    v = confirm(
        store,
        v,
        transmission_scope_confirmed=True,
        affected_locations=7,
        construction_start="2032-09-13",
    )
    assert "undetermined" in v["context"]["material_verdict"]
    assert v["context"]["hours"]["baseline"] == 84
    with pytest.raises(ValueError):
        store.revise(
            v["id"], 2, "chat", {}, "All 3 sites include transmission and distribution"
        )
    with pytest.raises(ValueError):
        store.revise(v["id"], 2, "chat", {}, "Work type: transmission and fiber")
    v = store.revise(
        v["id"], 2, "chat", {}, "All 7 sites include transmission and distribution"
    )
    assert "7 × 16 hours = 112" in v["messages"][-1]["text"]
    assert store.get(v["id"], 2)["context"]["hours"]["baseline"] == 84


def test_sourced_aa_risks_and_critical_paths_survive_procurement_revisions(
    store, monkeypatch
):
    from pge_agent.intake_model import cited_fact

    hazard = "Winter access may delay the survey."
    driver = "Railway isolation controls access to the span."
    staging = "Hold detailed design until the railway issues its survey."

    def reader(document, *args):
        page = document.pages[1]
        fact = cited_fact(
            document, page, dict(field="aa_risks", literal=hazard, quote=hazard)
        )
        constraint = cited_fact(
            document,
            page,
            dict(field="aa_timing_constraints", literal=staging, quote=staging),
        )
        return [fact, constraint], [], "Synthetic evidence reader"

    monkeypatch.setattr("pge_agent.application.sessions.extract_local", reader)
    v = store.upload(
        pdf(
            [
                "Project type: Transmission line",
                "Affected locations: 4",
                "Construction start: 2032-04-14",
            ],
            [hazard, "Critical path: " + driver, staging],
        ),
        "rail-span.pdf",
        date(2028, 3, 1),
    )
    selected = [
        f["evidence_id"]
        for f in v["facts"]
        if f["field"] in {"aa_risks", "aa_timing_constraints"}
    ]
    with pytest.raises(ValueError, match="cited risk evidence"):
        confirm(store, v, aa_risks=[])
    v = confirm(
        store,
        v,
        reviewed_fact_ids=selected,
        material_scope_confirmed=True,
        materials=[
            dict(
                name="Custom anchor",
                delivery="2032-01-05",
                commitment="Dated delivery notice",
            )
        ],
    )
    assert (
        v["status"] == "blocked"
        and v["context"]["material_assessment"]["status"] == "infeasible"
    )
    assert "infeasible" in v["context"]["material_verdict"]
    assert any(
        s["section"] == "Design timing constraint" and s["text"] == staging
        for s in v["project"]["aa_passages"]
    )
    risks = v["context"]["risk_register"]
    assert {
        (r["driver"], r["kind"], r["page"]) for r in risks if r["source"] == "AA"
    } == {(hazard, "risk", 2), (driver, "critical_path", 2)}
    assert (
        next(r for r in risks if r["source"] == "Calculation")["inputs"]["margin_days"]
        < 0
    )
    v = store.revise(
        v["id"],
        v["revision"],
        "edit",
        dict(
            materials=[
                dict(
                    name="Custom anchor",
                    delivery="2031-01-05",
                    commitment="Revised supplier confirmation",
                )
            ]
        ),
    )
    v = store.generate(v["id"], v["revision"])
    assert v["plan"]["schedule"]["material_assessment"]["status"] == "verified"
    register = v["plan"]["schedule"]["risk_register"]
    assert not any(r.get("rule") == "Material site readiness" for r in register)
    assert all(
        r["page"] == 2 and r["driver"] in r["quote"]
        for r in register
        if r["source"] == "AA"
    )
    assert len([r for r in register if r["source"] == "AA"]) == 2


def test_historical_scenario_and_supplier_confirmation_are_independent(store):
    day = date(2029, 3, 1)
    start = day + timedelta(weeks=45)
    project = store.upload(pdf(["Project type: T-Line replacement"]), "delta.pdf", day)
    v = confirm(
        store, project, affected_locations=11, construction_start=start.isoformat()
    )
    materials = [
        dict(name="West crossing", specification="FRP poles"),
        dict(name="East span", specification="795 ACSS"),
    ]
    v = store.revise(
        v["id"], 2, "edit", dict(materials=materials, material_scope_confirmed=True)
    )
    poles, wire = v["context"]["materials"]
    assert (
        poles["lead_weeks"] is None and poles["historical_scenario"]["days_late"] == 49
    )
    assert (
        wire["lead_weeks"] == 85
        and wire["status"] == "clarify"
        and "supplier assumption" in wire["lead_source"]
        and wire["supplier_candidates"][0]["supplier"] == "Southwire"
    )
    assert "49 days late" in v["messages"][-1]["text"]
    scenario = poles["historical_scenario"]
    assert scenario["formal_order_by"] == (start - timedelta(weeks=50)).isoformat()
    assert scenario["assumed_order_date"] == (day + timedelta(weeks=2)).isoformat()
    assert (
        f"order-by date is {scenario['formal_order_by']}" in v["messages"][-1]["text"]
    )
    materials[1].update(
        supplier="Southwire",
        status="not ordered",
        commitment="Synthetic purchasing check",
    )
    v = store.revise(v["id"], 3, "edit", dict(materials=materials))
    assert v["status"] == "blocked" and v["context"]["materials"][1]["lead_weeks"] == 85
    materials[1].update(
        delivery=(day + timedelta(weeks=14)).isoformat(),
        commitment="Synthetic site receipt",
    )
    v = store.revise(v["id"], 4, "edit", dict(materials=materials))
    assert (
        v["status"] == "context" and "undetermined" in v["context"]["material_verdict"]
    )
    assert "conflict for East span is resolved" in v["messages"][-1]["text"]


@pytest.mark.parametrize(
    "content",
    [
        [
            "The circuit contains 1,216 structures. The work affects 8 sites.",
            "Construction begins on 4 April 2033.",
        ],
        [
            ("Construction start date", "Circuit total", "Affected locations"),
            ("04/04/2033", "1,216", "8"),
        ],
        [
            ("Locations affected", "8"),
            ("Construction start", "2033-04-04"),
            ("Total circuit structures", "1216"),
        ],
    ],
)
def test_equivalent_layouts_across_saved_workflow(store, content):
    view = store.upload(
        pdf(
            ["Project Type: Transmission line rebuild at substation entrance"], content
        ),
        "estuary-crossing.pdf",
        date(2028, 6, 3),
    )
    p = view["project"]
    assert (
        p["construction_start"],
        p["affected_locations"],
        p["circuit_structures"],
    ) == ("2033-04-04", 8, 1216)
    assert all(
        f["page"] == 2 for f in view["facts"] if f["field"] == "affected_locations"
    )
    v = confirm(store, view)
    ctx = v["context"]
    assert v["plan"] is None and ctx["hours"]["total"] == 96
    assert (
        ctx["guardrails"]["milestones"][0]["latest"]
        == (date(2033, 4, 4) - timedelta(weeks=16)).isoformat()
    )
    assert not ctx["materials"] and ctx["guardrails"]["provisional"]
    assert store.get(v["id"], 2)["context"] == ctx


def test_meaningful_scope_material_and_schedule_changes(store):
    v = store.upload(
        pdf(
            [
                "Project Type: T-line tower refurbishment",
                "Affected locations: 315",
                "Construction start: 2035-03-02",
            ]
        ),
        "summit.pdf",
        date(2028, 2, 1),
    )
    v = confirm(store, v)
    assert v["context"]["hours"]["total"] == 3780
    v = store.revise(
        v["id"],
        2,
        "edit",
        dict(
            interface="distribution_fiber",
            complexity="high",
            materials=[
                dict(
                    name="Crossarms",
                    supplier="Independent shop",
                    specification="site-fabricated",
                    lead_weeks=13,
                    lead_source="Engineer-reviewed quote",
                    lead_as_of="2028-01-29",
                ),
                dict(
                    name="Switch assembly",
                    supplier="SEECO",
                    specification="switch with RG post insulators",
                ),
                dict(
                    name="Jumper clamps",
                    supplier="Southwire",
                    specification="ACSS hardware",
                ),
            ],
            contracted_engineering=True,
            permitting="Wetland crossing",
            material_scope_confirmed=True,
        ),
    )
    ctx = v["context"]
    assert ctx["hours"]["total"] == 6300
    assert (
        ctx["guardrails"]["milestones"][0]["latest"]
        == (date(2035, 3, 2) - timedelta(weeks=20)).isoformat()
    )
    first, assembly, clamps = ctx["materials"]
    assert (
        first["initiate_by"]
        == (date(2035, 3, 2) - timedelta(weeks=30 + 13 + 2)).isoformat()
    )
    assert (
        assembly["lead_weeks"]
        is clamps["lead_weeks"]
        is ctx["controlling_earliest"]
        is None
    )
    assert any("permit deadline" in u for u in ctx["unknowns"])
    assert (
        ctx["project"]["contracted_engineering"]
        and ctx["rules"]["contracting_lead_months"] == 3.5
    )
    assert "contractor_ready" not in ctx["project"]
    moved = store.revise(
        v["id"],
        3,
        "edit",
        dict(
            construction_start="2035-03-16",
            materials=list(reversed(ctx["project"]["materials"])),
        ),
    )
    assert moved["context"]["hours"] == ctx["hours"]
    assert (
        moved["context"]["materials"][-1]["initiate_by"]
        == (date.fromisoformat(first["initiate_by"]) + timedelta(days=14)).isoformat()
    )
    uncertain = store.revise(v["id"], 4, "edit", dict(complexity="very_high"))
    assert not uncertain["context"]["guardrails"]["milestones"]
    blocked = store.revise(v["id"], 5, "edit", dict(construction_start="2028-03-01"))
    assert blocked["status"] == "blocked" and "hours" not in blocked["context"]
    assert store.get(v["id"], 3)["context"] == ctx


def test_unknown_and_conflicting_intake_including_image_page(store):
    with pymupdf.open(
        stream=pdf(
            [
                "The full circuit has 730 structures.",
                "If funded, the project affects 91 sites.",
                "Construction starts on 2031-02-10.",
            ],
            ["Construction begins on 2031-05-10."],
        ),
        filetype="pdf",
    ) as doc:
        image = doc[0].get_pixmap().tobytes("png")
        doc.new_page().insert_image(pymupdf.Rect(0, 0, 400, 400), stream=image)
        data = doc.tobytes()
    v = store.upload(data, "crossing.pdf")
    assert (
        v["project"]["affected_locations"] is v["project"]["construction_start"] is None
    )
    assert v["project"]["circuit_structures"] == 730
    assert any(
        "Conflicting AA values for construction_start" in w for w in v["warnings"]
    )
    assert any("Page 3: no readable text" in w for w in v["warnings"])
    with pytest.raises(ValueError):
        confirm(
            store,
            v,
            affected_locations=11,
            construction_start="2031-05-10",
            project_type="Substation automation",
        )
    revised = confirm(
        store,
        v,
        affected_locations=11,
        construction_start="2031-05-10",
        project_type="River crossing",
        transmission_scope_confirmed=True,
    )
    assert revised["context"]["hours"]["total"] == 132


def test_candidate_comparison_respects_configuration_and_input_order(rulebook):
    reference = load_reference(rulebook)["conductor"]
    names = [
        "4 ACSR",
        "266.8 AAC",
        "336.4 AAC",
        "715.5 AAC Bundle",
        "Unlisted composite",
    ]
    options = [
        dict(name=name, structures={}, costs=dict.fromkeys(COST_FIELDS, 0))
        for name in names
    ]
    p = ForecastProject(
        project_type="New transmission line",
        line_miles=11.5,
        conductor=dict(applicable=True, season="winter", amps=300, options=options),
    )
    initial = evaluate(p, reference)
    assert len(initial["candidates"]) == 5 and all(
        c["total"] is None for c in initial["candidates"]
    )
    p.conductor.options[3].wire_length_ft = 106000
    changed = evaluate(p, reference)
    assert changed["candidates"][3]["total"] == pytest.approx(
        reference["catalog"][names[3]]["cost_ft"] * 106000
    )
    assert changed["financial_preference"] is None
    p.conductor.options.pop()
    p.conductor.workbook_geometry = True
    winter = evaluate(p, reference)
    assert (
        winter["financial_preference"] and winter["candidates"][0]["eligible"] is False
    )
    p.conductor.options.reverse()
    assert (
        evaluate(p, reference)["financial_preference"] == winter["financial_preference"]
    )
    p.conductor.amps = 1700
    revised = evaluate(p, reference)
    assert revised["financial_preference"] == "715.5 AAC Bundle"
    p.conductor.season = "summer"
    assert evaluate(p, reference)["financial_preference"] is None


def test_rejected_scope_does_not_become_project_work(store):
    v = store.upload(
        pdf(
            [
                "Rejected alternative",
                "Affected locations: 83",
                "Long-lead material: Bespoke poles",
            ],
            ["Construction start: 2031-02-10"],
            [
                "Approved scope",
                "Project type: T-line crossing",
                "Affected locations: 5",
                "Construction start: 2035-02-12",
            ],
        ),
        "crossing-options.pdf",
    )
    assert not v["project"]["materials"]
    assert (
        v["project"]["affected_locations"] is None
    )  # Competing values require review.
    result = confirm(store, v, affected_locations=5, construction_start="2035-02-12")
    assert result["context"]["hours"]["total"] == 60
    assert not any(f["value"] == "Bespoke poles" for f in result["context"]["evidence"])
    assert any(f["value"] == "Bespoke poles" for f in result["facts"])


def test_local_model_citations_opt_in_and_failure_recovery(store, monkeypatch):
    source = (
        "Along the tidal reach, crews will renew hardware at seven sites (7 locations)."
    )
    material = "Procurement shall include marine-grade anchor rods."
    candidate = "Evaluate the 954 AAC for the crossing."
    rows = [
        dict(field="affected_locations", literal="7", quote=source),
        dict(field="materials", literal="marine-grade anchor rods", quote=material),
        dict(field="conductor.candidate", literal="954 AAC", quote=candidate),
        dict(
            field="circuit_structures",
            literal="29",
            quote="The circuit contains 29 structures.",
        ),
        dict(
            field="confirmed_start",
            literal="2032-01-15",
            quote="Construction start: 2032-01-15",
        ),
    ]

    class Server(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.server.inputs.append(body["messages"][1]["content"])
            self.send_response(200)
            self.end_headers()
            response_rows = {
                "facts": [
                    dict(
                        field=row["field"],
                        literal=row["literal"],
                        first_line=i,
                        last_line=i,
                    )
                    for row, i in zip(rows, [1, 2, 3, 98, 4])
                ]
            }
            response = {
                "choices": [{"message": {"content": json.dumps(response_rows)}}]
            }
            self.wfile.write(json.dumps(response).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    server.inputs = []
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv(
        "PGE_INTAKE_MODEL_URL",
        f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
    )
    monkeypatch.setenv("PGE_INTAKE_MODEL", "synthetic-reader")
    data = pdf(
        [
            source,
            material,
            candidate,
            "Construction start: 2032-01-15",
            "Project Type: T-line crossing",
        ]
    )
    try:
        v = store.upload(data, "tidal.pdf")
        assert source in server.inputs[0]
        assert v["status"] == "confirmation" and v["project"]["affected_locations"] == 7
        assert (
            not v["project"]["materials"] and not v["project"]["conductor"]["options"]
        )
        assert v["project"]["circuit_structures"] is None and any(
            "discarded 2" in w for w in v["warnings"]
        )
        ids = [
            f["evidence_id"]
            for f in v["facts"]
            if f["field"] in ("materials", "conductor.candidate")
        ]
        result = confirm(store, v, reviewed_fact_ids=ids)
        ctx = result["context"]
        assert ctx["hours"]["total"] == 84
        assert ctx["materials"][0]["name"] == "marine-grade anchor rods"
        assert ctx["conductor"]["candidates"][0]["name"] == "954 AAC"
        assert ctx["conductor"]["selected"] is None and result["plan"] is None
        assert result["events"][0]["inputs"]["reviewed_fact_ids"] == ids
        edited = store.revise(v["id"], 2, "edit", {"affected_locations": 19})
        assert not any(
            f["field"] == "affected_locations" for f in edited["context"]["evidence"]
        )
        assert edited["context"]["hours"]["baseline"] == 228
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
    for url in (
        "http://192.0.2.1/model",
        f"http://127.0.0.1:{server.server_port}/closed",
    ):
        monkeypatch.setenv("PGE_INTAKE_MODEL_URL", url)
        v = store.upload(data, "tidal.pdf")
        assert v["project"]["affected_locations"] is None and any(
            "Local model unavailable" in w for w in v["warnings"]
        )
        assert (
            confirm(store, v, affected_locations=7)["context"]["hours"]["baseline"]
            == 84
        )
