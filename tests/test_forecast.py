from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from shutil import copytree
from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pymupdf
import pytest
from pge_agent.application.sessions import Conflict, Sessions
from pge_agent.engineering.inputs import ForecastProject, Material
from pge_agent.engineering.conductor import COST_FIELDS, evaluate
from pge_agent.engineering.calculations import material_timing
from pge_agent.engineering.references import load_reference
from pge_agent.planning import forecast as planner


def workbook_sheet(book, number):
    strings = [
        "".join(t.text or "" for t in item.findall(".//{*}t"))
        for item in ET.fromstring(book.read("xl/sharedStrings.xml"))
    ]
    sheet = ET.fromstring(book.read(f"xl/worksheets/sheet{number}.xml"))
    values = {}
    for cell in sheet.findall(".//{*}c"):
        value = cell.findtext("{*}v")
        if value in (None, ""):
            continue
        if cell.get("t") == "s":
            value = strings[int(value)]
        elif cell.get("t") not in ("str", "e"):
            value = float(value)
        values[cell.get("r")] = value
    return values


ROOT = Path(__file__).resolve().parents[1]
AA = ROOT / "tests/fixtures/north-valley-synthetic-aa.pdf"
DAY = date(2026, 12, 8)


@pytest.fixture
def service(tmp_path, rulebook, monkeypatch):
    monkeypatch.delenv("PGE_LOCAL_MODEL", raising=False)
    return Sessions(tmp_path, rulebook)


def confirm(s):
    v = s.upload(AA.read_bytes(), AA.name, DAY)
    return s.revise(
        v["id"],
        1,
        "confirm",
        dict(construction_start="2027-11-18", affected_locations=42),
    )


def test_persist_revise_and_accept(service, tmp_path, rulebook):
    v = confirm(service)
    key = v["id"]
    ctx = v["context"]
    assert ctx["hours"]["baseline"] == 504
    assert ctx["history"]["status"] == "unavailable"
    assert ctx["project"]["circuit_structures"] == 110
    assert ctx["materials"][0]["lead_weeks"] is None
    assert v["status"] == "context" and v["plan"] is None and v["pdf_hash"] is None
    with pytest.raises(KeyError):
        service.binary(key, 2)
    v = service.generate(key, 2)
    assert v["plan"]["schedule"]["unallocated"] == 504
    with pytest.raises(ValueError, match="Resolve"):
        service.accept(key, 2, v["pdf_hash"])
    draft = service.binary(key, 2)
    revised = service.revise(key, 2, "chat", {}, "Change affected locations to 45")
    assert revised["context"]["hours"]["baseline"] == 540
    assert service.get(key, 2)["context"] == ctx
    assert Sessions(tmp_path, rulebook).get(key)["revision"] == 3
    with pytest.raises(Conflict):
        service.revise(key, 2, "chat", {}, "Change complexity to high")
    with pytest.raises(ValueError):
        service.revise(
            key,
            3,
            "chat",
            {},
            "Change affected locations to 20 then change complexity to high",
        )
    v = service.revise(
        key,
        3,
        "edit",
        dict(
            materials=[
                dict(
                    name="FRP poles",
                    status="ordered",
                    commitment="Synthetic confirmed site receipt",
                    delivery="2027-01-01",
                )
            ],
            material_scope_confirmed=True,
            phase_hours=dict(walkdown=280, design=160, qc=100),
            engineers=2,
            reviewers=1,
            holidays=[],
        ),
    )
    assert v["status"] == "context"
    v = service.generate(key, 4)
    assert not v["plan"]["schedule"]["findings"]
    assert v["context"]["engineer_review"]["affected_locations"]["revision"] == 3
    accepted = service.accept(key, 4, v["pdf_hash"])
    assert accepted["status"] == "accepted"
    with pytest.raises(Conflict):
        service.accept(key, 2, sha256(draft).hexdigest())
    pdf = service.binary(key, 4)
    assert sha256(pdf).hexdigest() == accepted["accepted"]["pdf_hash"]
    assert service.binary(key, 2) == draft and draft != pdf
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        txt = " ".join(p.get_text() for p in doc)
    for title in (
        "Executive Summary",
        "Project Snapshot",
        "Schedule Control Dashboard",
        "Required Milestone Dates",
        "Long-Lead Material Schedule",
        "Engineering Hours Forecast",
        "Critical Path and Risks",
        "Assumptions and Source Basis",
    ):
        assert title in txt
    assert "540" in txt


def test_procurement_interrupt_recovery(service):
    v = confirm(service)
    key = v["id"]
    material = dict(
        name="Conductor",
        supplier="Southwire",
        specification="795 ACSS",
        status="not ordered",
        commitment="Synthetic PE confirmation",
    )
    v = service.revise(key, 2, "edit", {"materials": [material]})
    row = v["context"]["materials"][0]
    assert v["status"] == "blocked" and row["status"] == "blocked"
    assert not {"history", "hours", "guardrails"} & v["context"].keys()
    assert v["events"][-1]["stage"] == "Procurement clarification"
    with pytest.raises(Conflict):
        service.generate(key, v["revision"])
    assert row["lead_weeks"] == 85
    need = date(2027, 11, 18) - timedelta(weeks=30)
    assert row["formal_order_by"] == (need - timedelta(weeks=85)).isoformat()
    assert row["initiate_by"] == (need - timedelta(weeks=87)).isoformat()
    assert row["earliest_construction"] == (DAY + timedelta(weeks=117)).isoformat()
    material.update(status="reserved", commitment="Reservation only")
    v = service.revise(key, 3, "edit", {"materials": [material]})
    assert v["context"]["materials"][0]["status"] == "clarify"
    material.update(
        delivery=need.isoformat(),
        commitment="Synthetic supplier confirmed on-site delivery",
    )
    v = service.revise(key, 4, "edit", {"materials": [material]})
    assert v["status"] == "context" and v["plan"] is None
    assert v["context"]["materials"][0]["confirmed_delivery"] == need.isoformat()


def test_supplier_gaps_and_fixed_need(rulebook):
    rules = load_reference(rulebook)
    m = Material(name="wire", supplier="Southwire", specification="ACSR", strands=24)
    assert material_timing(m, date(2030, 1, 1), DAY, rules)["lead_weeks"] is None
    m = Material(name="wire", supplier="Other", specification="ACSS")
    assert material_timing(m, date(2030, 1, 1), DAY, rules)["lead_weeks"] is None
    m = Material(
        name="wire",
        supplier="Southwire",
        specification="ACSS",
        need_by=DAY,
        delivery=DAY + timedelta(days=1),
        commitment="Confirmed",
    )
    r = material_timing(m, date(2030, 1, 1), DAY, rules)
    assert (
        r["fixed_need_conflict"]
        and r["earliest_construction"] is None
        and r["status"] == "blocked"
    )


def test_engineer_supplies_missing_very_high_deadlines(service):
    v = confirm(service)
    key = v["id"]
    v = service.revise(key, 2, "edit", {"complexity": "very_high"})
    assert not v["context"]["guardrails"]["milestones"]
    dates = {"30%": "2027-02-01", "60%": "2027-04-05"}
    with pytest.raises(ValueError, match="engineering basis"):
        service.revise(key, 3, "edit", {"reviewed_design_deadlines": dates})
    v = service.revise(
        key,
        3,
        "edit",
        {
            "reviewed_design_deadlines": dates,
            "design_deadline_basis": "Engineer-reviewed schedule for this project",
        },
    )
    assert [r["latest"] for r in v["context"]["guardrails"]["milestones"]] == list(
        dates.values()
    )
    assert not any("complexity milestone" in u for u in v["context"]["unknowns"])


def test_agent_allocation_preserves_reviewed_hours_and_reconciles(service):
    context = confirm(service)["context"]
    context["project"]["phase_hours"] = {"walkdown": 101.5}
    example = planner.offline(context)
    allocation = planner.AllocationProposal(
        **example.model_dump(exclude={"tasks", "design_timing"}),
        tasks=[
            planner.WeightedTask(
                **t.model_dump(exclude={"hours"}), relative_effort=weight
            )
            for t, weight in zip(example.tasks, [12, 7, 3])
        ],
    )
    proposal = allocation.allocate(context)
    assert [t.hours for t in proposal.tasks] == [101.5, 281.75, 120.75]
    assert planner.schedule(context, proposal)["unallocated"] == 0
    allocation.tasks[1].relative_effort = None
    assert [t.hours for t in allocation.allocate(context).tasks] == [101.5, None, None]


def test_reviewed_uncertainty_is_sourced_and_invalidated_with_scope(service):
    from pge_agent.reporting.template import hours_rows

    v = confirm(service)
    key = v["id"]
    wrong = {"low": 100, "high": 200, "basis": "Reviewed scope."}
    with pytest.raises(ValueError, match="504 hours"):
        service.revise(key, 2, "edit", {"workload_range": wrong})
    supported = dict(
        low=450, high=550, confidence="Moderate", basis="Reviewed quantity scenarios."
    )
    revised = service.advance(key, 2, "edit", {"workload_range": supported})
    rows = dict(hours_rows(revised["context"], revised["plan"]))
    assert rows["Low / High Range"] == "450 / 550 h. Reviewed quantity scenarios."
    assert rows["Confidence"] == "Moderate. Reviewed quantity scenarios."
    changed = service.revise(key, 3, "edit", {"affected_locations": 60})
    assert changed["project"]["workload_range"] is None
    assert service.get(key, 3)["project"]["workload_range"] == supported


def test_supplier_range_only_needs_a_decision_when_it_changes_feasibility(rulebook):
    rules = load_reference(rulebook)
    quote = dict(rules["catalog"][0], supplier="Synthetic second supplier", weeks=50)
    rules["catalog"] = [*rules["catalog"], quote]
    wire = Material(name="ACSS")
    for horizon, expected in [(90, "clarify"), (130, "conditional")]:
        result = material_timing(wire, DAY + timedelta(weeks=horizon), DAY, rules)
        assert result["lead_range_weeks"] == [50, 85]
        assert result["status"] == expected
    strands = Material(name="Southwire 795 ACSR 30-strand")
    assert (
        material_timing(strands, DAY + timedelta(weeks=130), DAY, rules)["lead_weeks"]
        == 72
    )


def test_project_capacity_and_conditional_material_approval(service):
    v = confirm(service)
    key = v["id"]
    inputs = dict(
        construction_start="2031-04-08",
        affected_locations=6,
        engineers=1,
        reviewers=1,
        materials=[dict(name="RG post insulators")],
        material_scope_confirmed=True,
        phase_hours={"walkdown": 24, "design": 40, "qc": 8},
    )
    draft = service.advance(key, 2, "edit", inputs)
    schedule = draft["plan"]["schedule"]
    assert draft["context"]["materials"][0]["status"] == "conditional"
    assert schedule["procurement"][0]["projected_delivery"] and not schedule["findings"]
    assert service.accept(key, 3, draft["pdf_hash"])["status"] == "accepted"
    later = service.advance(key, 3, "edit", {"engineering_allocation": 0.5})
    slower = later["plan"]["schedule"]
    # Both allocations can meet the target. A lower allocation requires an earlier start.
    assert slower["forecast_ifc"] == schedule["forecast_ifc"]
    assert slower["tasks"][0]["start"] < schedule["tasks"][0]["start"]
    no_staff = service.advance(key, 4, "edit", {"engineers": 0})
    assert no_staff["plan"]["schedule"]["forecast_ifc"] is None
    assert "contracted support" in no_staff["plan"]["schedule"]["staffing"]
    with pytest.raises(ValueError, match="Resolve"):
        service.accept(key, 5, no_staff["pdf_hash"])
    with pytest.raises(ValueError, match="reconcile"):
        service.advance(key, 5, "edit", {"phase_hours": {"design": 999}})
    assert service.get(key)["latest"] == 5


def test_later_procurement_start_and_actual_order_use_distinct_clocks(rulebook):
    rules = load_reference(rulebook)
    start = DAY + timedelta(weeks=130)
    later = DAY + timedelta(weeks=3)
    material = Material(
        name="River crossing wire",
        supplier="Southwire",
        specification="ACSS",
        earliest_initiation=later,
    )
    row = material_timing(material, start, DAY, rules)
    assumed_order = later + timedelta(weeks=2)
    assert row["assumed_order_date"] == assumed_order.isoformat()
    assert row["actual_order_date"] is None
    assert row["expected_delivery"] == (assumed_order + timedelta(weeks=85)).isoformat()
    placed = DAY - timedelta(days=5)
    ordered = material.model_copy(
        update=dict(status="ordered", order_date=placed, commitment="Reviewed PO")
    )
    existing = material_timing(ordered, start, DAY, rules)
    assert existing["assumed_order_date"] is None
    assert existing["actual_order_date"] == placed.isoformat()
    assert existing["expected_delivery"] == (placed + timedelta(weeks=85)).isoformat()
    assert existing["formal_order_by"] == row["formal_order_by"]


def test_filled_workbook(rulebook, archive):
    rules = load_reference(rulebook)
    with ZipFile(archive) as z:
        name = next(n for n in z.namelist() if n.endswith("Filled_v2.xlsx"))
        with ZipFile(BytesIO(z.read(name))) as book:
            sheet = workbook_sheet(book, 2)
    structure_names = list(rules["conductor"]["structures"])
    options = []
    for col in "BCE":
        options.append(
            dict(
                name=sheet[col + "13"],
                structures={
                    k: int(sheet.get(col + str(i), 0))
                    for i, k in enumerate(structure_names, 20)
                },
                costs={
                    k: sheet[col + str(i)]
                    for k, i in zip(COST_FIELDS, [29, 30, 31, 32, 34, 35, 36])
                },
            )
        )
    p = ForecastProject(
        project_type="T-Line reconductoring",
        line_miles=sheet["B6"],
        conductor=dict(
            applicable=True,
            workbook_geometry=True,
            season="summer",
            amps=sheet["B8"],
            options=options,
        ),
    )
    assessment = evaluate(p, rules["conductor"])
    assert assessment["screen"] == "pending" and assessment["selected"] is None
    assert assessment["financial_preference"] == sheet["B45"]
    assert assessment["recommendation"] is None
    for c, col in zip(assessment["candidates"], "BCE"):
        assert c["total"] == pytest.approx(sheet[col + "38"])
        assert c["unit_cost"] == pytest.approx(sheet[col + "42"])
    p.conductor.amps = 100000
    assert evaluate(p, rules["conductor"])["financial_preference"] is None


def test_model_replans_then_requests_engineer(service, monkeypatch):
    v = confirm(service)
    c = v["context"]
    monkeypatch.setenv("PGE_LOCAL_MODEL", "test")
    monkeypatch.setenv("PGE_LOCAL_MODEL_URL", "http://127.0.0.1")
    attempts = []

    def model(saved, feedback):
        assert saved is c
        attempts.append(len(feedback))
        p = planner.offline(saved)
        if not feedback:
            p.tasks[-1].after = []
        return p

    monkeypatch.setattr(planner, "model_proposal", model)
    plan = planner.make_plan(c)
    assert plan["mode"] == "Local model" and attempts == [0, 1]
    assert "Final QC" in plan["attempts"][0]["error"]
    assert plan["schedule"]["findings"]


def test_rulebook_is_standalone_and_pinned(tmp_path, rulebook):
    folder = copytree(rulebook, tmp_path / "rules")
    sessions = Sessions(tmp_path / "workspace", folder)
    v = confirm(sessions)
    rules = v["context"]["rules"]
    assert set(rules["digests"]) == {
        "engineering-policy.json",
        "supplier-leads.json",
        "conductor-catalog.json",
    }
    assert any(row["status"] == "provisional" for row in rules["register"])
    assert any(row["status"] == "unresolved" for row in rules["register"])
    # Change this isolated test edition and check both sides of the session boundary.
    path = folder / "engineering-policy.json"
    policy = json.loads(path.read_bytes())
    policy["rates"]["provisional"] = 17
    path.write_text(json.dumps(policy), encoding="utf-8")
    older = sessions.revise(v["id"], 2, "edit", {"affected_locations": 5})
    assert older["context"]["hours"]["total"] == 60
    newer = confirm(sessions)
    assert newer["context"]["hours"]["baseline"] == 42 * 17
    assert rules["digests"] != newer["context"]["rules"]["digests"]


def test_archived_design_register_stays_out_of_plans_and_new_revisions(
    service, monkeypatch
):
    v = confirm(service)
    archived = v["context"]["rules"].copy()
    archived.pop("format_version")
    archived.pop("advanced_review_hours_per_location")
    archived.update(
        register=[{"basis": "private design memo"}], digests={"START_HERE.md": "old"}
    )
    key = v["id"]
    with service.connection() as db:
        raw = json.loads(
            db.execute(
                "SELECT payload FROM revisions WHERE session=? AND revision=2", (key,)
            ).fetchone()[0]
        )
        raw["context"]["rules"] = archived
        raw["context"]["hours"]["source"] = "facilitator notes"
        db.execute(
            "UPDATE revisions SET payload=? WHERE session=? AND revision=2",
            (json.dumps(raw), key),
        )
        db.execute(
            "UPDATE sessions SET rules=? WHERE id=?", (json.dumps(archived), key)
        )
    seen = []

    def propose(context, feedback):
        seen.append(json.dumps(context))
        return planner.offline(context)

    monkeypatch.setenv("PGE_LOCAL_MODEL", "test")
    monkeypatch.setenv("PGE_LOCAL_MODEL_URL", "http://127.0.0.1")
    monkeypatch.setattr(planner, "model_proposal", propose)
    service.generate(key, 2)
    assert len(seen) == 1
    for marker in ("START_HERE.md", "private design memo", "facilitator notes"):
        assert marker not in seen[0]
    revised = service.revise(key, 2, "edit", {"affected_locations": 5})
    assert "private design memo" not in json.dumps(revised["context"])
    assert revised["context"]["hours"]["total"] == 60
    assert service.get(key, 2)["context"]["rules"] == archived


def test_contracting_toggle_revises_legacy_project_without_vendor_date(service):
    first = confirm(service)
    key = first["id"]
    with service.connection() as db:
        payload = json.loads(
            db.execute(
                "SELECT payload FROM revisions WHERE session=? AND revision=2", (key,)
            ).fetchone()[0]
        )
        payload["project"]["contractor_ready"] = "2099-01-01"
        db.execute(
            "UPDATE revisions SET payload=? WHERE session=? AND revision=2",
            (json.dumps(payload), key),
        )
    yes = service.revise(
        key,
        2,
        "edit",
        {
            "contracted_engineering": True,
            "engineers": 1,
            "reviewers": 1,
            "phase_hours": {"walkdown": 200, "design": 280, "qc": 24},
            "target_ifc": None,
        },
    )["context"]
    shifted = service.generate(key, 3)["plan"]["schedule"]
    no = service.revise(key, 3, "edit", {"contracted_engineering": False})["context"]
    assert yes["hours"] == no["hours"] == first["context"]["hours"]
    assert yes["guardrails"]["external_ifc"] == no["guardrails"]["external_ifc"] is None
    baseline = service.generate(key, 4)["plan"]["schedule"]
    assert (
        shifted["forecast_ifc"]
        > shifted["internal_baseline_ifc"]
        == baseline["forecast_ifc"]
    )
    assert any("3.5 months" in item for item in shifted["assumptions"])
    assert yes["project"]["confirmed_start"] == no["project"]["confirmed_start"]
    assert not any("contract" in item.lower() for item in no["unknowns"])
    assert "contractor_ready" not in yes["project"]
    assert service.get(key, 2)["project"]["contractor_ready"] == "2099-01-01"


def test_atomic_revision(service):
    v = confirm(service)

    def revise(n):
        try:
            return service.revise(v["id"], 2, "edit", {"affected_locations": n})[
                "revision"
            ]
        except Conflict:
            return None

    with ThreadPoolExecutor(2) as pool:
        result = list(pool.map(revise, [35, 36]))
    assert result.count(3) == 1 and result.count(None) == 1
