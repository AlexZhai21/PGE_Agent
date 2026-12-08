from contextlib import contextmanager
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import json
import sqlite3
import re

from ..engineering.calculations import calculate, contracting_condition
from ..engineering.forecast_review import material_assessment, risk_register
from ..engineering.conductor_intake import extract_conductor, populate_conductor
from ..engineering.inputs import ForecastProject, Material
from ..engineering.references import load_reference, operational_rules
from ..intake import DocumentParser, FactExtractor, apply_facts, autofill_candidates
from ..intake_model import FIELDS, extract_local
from ..contracts.common import EvidenceItem
from ..providers.group1 import (
    UnavailableRetriever,
    installed_retriever,
    validate_history,
)
from ..planning.forecast import make_plan, offline, schedule
from ..reporting.forecast import build_pdf
from .edits import chat_patch
from .conversation import Change, ChatUnavailable, proposed_patch
from .review import conductor_finding, review_message


class Conflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def line_scope(kind):
    if re.search(r"\b(no|excluding|except|alternative|possible)\b", kind, re.I):
        return "unknown"
    if re.search(
        r"\b(t[- ]?line|transmission[- ]lines?|reconductor(?:ing)?)\b", kind, re.I
    ):
        return "supported"
    if re.search(r"\b(substation|mpac)\b", kind, re.I):
        return "unsupported"
    return "unknown"


class Sessions:
    def __init__(self, folder, reference, retriever=None, conversation=None):
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.db = Path(folder) / "forecasts.sqlite3"
        self.reference = Path(reference)
        self.retriever = retriever
        self.conversation = conversation
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,name TEXT NOT NULL,
                    filename TEXT NOT NULL, document BLOB NOT NULL, digest TEXT NOT NULL, facts TEXT NOT NULL,
                    rules TEXT NOT NULL, as_of TEXT NOT NULL, latest INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS revisions(session TEXT NOT NULL, revision INTEGER NOT NULL,
                    payload TEXT NOT NULL, pdf BLOB, PRIMARY KEY(session, revision));
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def list(self):
        with self.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT id,name,latest FROM sessions ORDER BY rowid DESC"
                )
            ]

    def previously_enabled_synthetic_read(self, digest):
        with self.connection() as db:
            row = db.execute(
                "SELECT r.payload FROM sessions s JOIN revisions r ON r.session=s.id AND r.revision=1 "
                "WHERE s.digest=? ORDER BY s.rowid DESC LIMIT 1",
                (digest,),
            ).fetchone()
        if not row:
            return False
        intake = json.loads(row[0])
        method = intake["events"][0]["output"].get("method", "").lower()
        return bool(
            intake.get("synthetic_chat")
            and intake.get("synthetic_read", "openai synthetic aa reader" in method)
        )

    def upload(
        self, data, filename, as_of=None, *, synthetic_chat=False, synthetic_read=False
    ):
        if synthetic_read and not (synthetic_chat and self.conversation):
            raise ValueError(
                "Hosted AA reading requires an enabled synthetic project and a configured model."
            )
        document = DocumentParser().parse(data, filename)
        facts = FactExtractor().extract(document)
        rules = load_reference(self.reference)
        facts.extend(extract_conductor(document, rules["conductor"]))
        proposed, warnings, method = (
            extract_local(document, self.conversation)
            if synthetic_read
            else extract_local(document)
        )
        # Prefer direct evidence when both readers identify exactly the same fact.
        # A quoted excerpt from the same scope paragraph is supporting evidence,
        # not a competing project scope. Keep the full direct passage.
        direct_scopes = [
            (f.page, " ".join(f.value.split()))
            for f in facts
            if f.field == "scope" and isinstance(f.value, str)
        ]
        by_id = {
            f.evidence_id: f
            for f in proposed
            if not (
                f.field == "scope"
                and any(
                    f.page == page and " ".join(str(f.value).split()) in passage
                    for page, passage in direct_scopes
                )
            )
        }
        by_id.update((f.evidence_id, f) for f in facts)
        facts = list(by_id.values())
        alternative_pages = FactExtractor.alternative_pages(document)
        for fact in facts:
            if fact.page in alternative_pages:
                fact.reason = "Review alternatives on this page"
        scalar = [f for f in facts if not f.field.startswith("conductor.")]
        project = apply_facts(
            ForecastProject(),
            (
                f
                for f in autofill_candidates(scalar)
                if not f.reason
                or (
                    f.reason
                    in ("Local model proposal", "OpenAI synthetic AA reader proposal")
                    and f.field in {"construction_start", "affected_locations"}
                )
            ),
        )
        direct = [f for f in facts if not f.reason]
        for field in ("conductor.baseline", "conductor.supplier"):
            if len({f.value for f in facts if f.field == field}) > 1:
                direct = [f for f in direct if f.field != field]
        populate_conductor(project, direct)
        key = uuid4().hex
        day = (as_of or date.today()).isoformat()
        scope = line_scope(project.project_type)
        status = "confirmation"
        message = (
            "This AA appears to describe substation work. Confirm a transmission-line component before forecasting."
            if scope == "unsupported"
            else "Please confirm the construction start and the number of affected locations."
        )
        if scope != "unsupported":
            missing = [
                label
                for label, value in (
                    ("requested construction start", project.construction_start),
                    ("number of affected locations", project.affected_locations),
                )
                if value is None
            ]
            if missing:
                message += (
                    " The AA leaves the "
                    + " and ".join(missing)
                    + " unclear. Please enter the missing information below."
                )
        original = [
            f.model_dump(mode="json")
            | {"status": "missing" if f.value is None else "proposed"}
            for f in facts
        ]
        directly_read = {(f.field, str(f.value)) for f in facts if not f.reason}
        conflicts = {}
        for fact in original:
            if (
                fact["field"]
                not in (
                    "materials",
                    "aa_risks",
                    "aa_critical_paths",
                    "aa_timing_constraints",
                    "aa_passages",
                    "conductor.candidate",
                )
                and fact["value"] is not None
            ):
                conflicts.setdefault(fact["field"], set()).add(fact["value"])
        warnings = [
            *document.warnings,
            *warnings,
            *[
                f"Page {n}: contains alternative scope. Review which facts apply."
                for n in sorted(alternative_pages)
            ],
            *[
                f"Conflicting AA values for {field}. Review the source pages."
                for field, values in conflicts.items()
                if len(values) > 1
            ],
        ]
        payload = dict(
            id=key,
            synthetic_chat=synthetic_chat,
            synthetic_read=synthetic_read,
            revision=1,
            status=status,
            project=project.model_dump(mode="json"),
            context=None,
            plan=None,
            pdf_hash=None,
            accepted=None,
            changes={},
            reviewable_facts=[
                f.evidence_id
                for f in facts
                if f.reason
                and (f.field, str(f.value)) not in directly_read
                and f.field in FIELDS
                and f.field not in {"construction_start", "affected_locations"}
            ],
            warnings=warnings,
            messages=[
                dict(role="engineer", text=filename),
                dict(role="assistant", text=message),
            ],
            events=[
                dict(
                    stage="AA intake",
                    inputs={"file": filename, "sha256": document.sha256},
                    output={
                        "scope": scope,
                        "method": method,
                        "facts": original,
                        "warnings": warnings,
                    },
                )
            ],
        )
        with self.connection() as db:
            db.execute(
                "INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    key,
                    project.project_name or filename,
                    filename,
                    data,
                    document.sha256,
                    json.dumps(original),
                    json.dumps(rules),
                    day,
                    1,
                ),
            )
            db.execute(
                "INSERT INTO revisions VALUES(?,?,?,NULL)",
                (key, 1, json.dumps(payload)),
            )
        return self.get(key)

    def get(self, key, revision=None):
        with self.connection() as db:
            meta = db.execute(
                "SELECT id,name,filename,latest,as_of,facts FROM sessions WHERE id=?",
                (key,),
            ).fetchone()
            if not meta:
                raise KeyError(key)
            row = db.execute(
                "SELECT payload FROM revisions WHERE session=? AND revision=?",
                (key, revision or meta["latest"]),
            ).fetchone()
            if not row:
                raise KeyError(revision)
            payload = json.loads(row[0])
            return payload | dict(
                chat_model=self.conversation.model
                if self.conversation and payload.get("synthetic_chat")
                else None,
                name=payload["project"]["project_name"] or meta["filename"],
                filename=meta["filename"],
                latest=meta["latest"],
                as_of=meta["as_of"],
                facts=json.loads(meta["facts"]),
            )

    def binary(self, key, rev=None):
        with self.connection() as db:
            if rev is None:
                row = db.execute(
                    "SELECT document FROM sessions WHERE id=?", (key,)
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT pdf FROM revisions WHERE session=? AND revision=?",
                    (key, rev),
                ).fetchone()
            if not row or not row[0]:
                raise KeyError(key)
            return row[0]

    def history(self, project):
        reviewed = project.historical_project()
        try:
            retriever = self.retriever or installed_retriever()
            result = validate_history(reviewed, retriever.retrieve(reviewed))
            if result.status == "demo":
                raise ValueError(
                    "Synthetic historical results cannot be used in this workflow."
                )
        except Exception as exc:
            result = UnavailableRetriever().retrieve(reviewed)
            result.limitations.append(
                f"Provider output unavailable ({type(exc).__name__})."
            )
        return result.model_dump(mode="json")

    def discuss(self, key, view, message):
        if not isinstance(message, str) or not 0 < len(message.strip()) <= 4000:
            raise ValueError(
                "Enter a forecast question or correction under 4,001 characters."
            )
        try:
            reply = self.conversation.reply(view, message)
        except ChatUnavailable:
            raise
        except (ValueError, KeyError, IndexError, OSError) as exc:
            raise ChatUnavailable(
                "OpenAI could not return a usable response. Retry or use Review inputs."
            ) from exc
        pending = None
        if reply.changes and view.get("context"):
            try:
                patch = proposed_patch(view["project"], reply.changes)
                ForecastProject.model_validate(view["project"] | patch)
            except ValueError:
                reply.answer = "I couldn't map that correction to a valid project input. Which item and value should change?"
            else:
                pending = dict(
                    id=uuid4().hex, changes=[c.model_dump() for c in reply.changes]
                )
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload FROM revisions JOIN sessions ON id=session AND latest=revision "
                "WHERE id=? AND revision=?",
                (key, view["revision"]),
            ).fetchone()
            payload = json.loads(row[0]) if row else None
            if not payload or payload["messages"] != view["messages"]:
                raise Conflict("The conversation changed. Reopen it before continuing.")
            payload["pending_change"] = pending
            payload["messages"].append(
                dict(role="engineer", text=message, chat_turn=True)
            )
            if not pending:
                payload["messages"].append(
                    dict(role="assistant", text=reply.answer, chat_turn=True)
                )
            db.execute(
                "UPDATE revisions SET payload=? WHERE session=? AND revision=?",
                (json.dumps(payload), key, view["revision"]),
            )
        return self.get(key)

    def advance(self, key, expected, action, values, message=""):
        view = self.revise(key, expected, action, values, message, automatic=True)
        if view["status"] == "context" and view["revision"] != expected:
            assessment = view["context"]["conductor"]
            if (
                assessment["recommendation"]
                and not assessment["selected"]
                and not view["context"].get("kept_conductor")
            ):
                return view
            return self.generate(key, view["revision"])
        return view

    def revise(self, key, expected, action, values, message="", *, automatic=False):
        view = self.get(key)
        if view["latest"] != expected:
            raise Conflict("This forecast has changed. Reopen the current revision.")
        if action == "chat" and view.get("chat_model"):
            return self.discuss(key, view, message)
        if action == "dismiss_change":
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT payload FROM revisions JOIN sessions ON id=session AND latest=revision "
                    "WHERE id=? AND revision=?",
                    (key, expected),
                ).fetchone()
                payload = json.loads(row[0]) if row else {}
                pending = payload.get("pending_change")
                if not pending or pending["id"] != values.get("id"):
                    raise Conflict("This proposed change is no longer current.")
                payload["pending_change"] = None
                payload["messages"].append(
                    dict(role="engineer", text="Kept the current forecast inputs.")
                )
                db.execute(
                    "UPDATE revisions SET payload=? WHERE session=? AND revision=?",
                    (json.dumps(payload), key, expected),
                )
            return self.get(key)
        if action == "confirm_change":
            pending = view.get("pending_change")
            if not pending or pending["id"] != values.get("id"):
                raise Conflict("This proposed change is no longer current.")
            changes = [Change.model_validate(c) for c in pending["changes"]]
            source = str(values.get("source") or "").strip()
            if (
                any(c.field in ("order_date", "delivery") for c in changes)
                and not source
            ):
                raise ValueError("Enter the source confirming the order or delivery.")
            values = proposed_patch(view["project"], changes, source)
            action = "edit"
            message = (
                "Confirmed "
                + ", ".join(
                    f"{c.material} {c.field.replace('_', ' ')} = {c.value}".strip()
                    for c in changes
                )
                + "."
            )
        if action == "accept":
            return self.accept(key, expected, values.get("pdf_hash"))
        if view["status"] == "unsupported":
            raise ValueError("Upload a supported T-Line AA.")
        old = view["project"]
        old.pop("contractor_ready", None)  # Retired input in older saved projects.
        reviewed_ids = []
        if action == "confirm":
            values = dict(values)
            if "aa_risks" in values or "aa_passages" in values:
                raise ValueError(
                    "Select cited risk evidence or timing constraints from the AA."
                )
            reviewed_ids = values.pop("reviewed_fact_ids", [])
            if reviewed_ids:
                facts = [EvidenceItem.model_validate(f) for f in view["facts"]]
                reviewed = [f for f in facts if f.evidence_id in reviewed_ids]
                if len(reviewed) != len(reviewed_ids) or any(
                    f.field not in FIELDS for f in reviewed
                ):
                    raise ValueError("Choose cited facts from this AA.")
                project = ForecastProject.model_validate(old)
                for field in {f.field for f in reviewed}:
                    if (
                        field
                        not in {
                            "materials",
                            "aa_risks",
                            "aa_critical_paths",
                            "aa_timing_constraints",
                            "conductor.candidate",
                        }
                        and len({f.value for f in reviewed if f.field == field}) > 1
                    ):
                        raise ValueError(f"Choose one reviewed value for {field}.")
                project = apply_facts(
                    project,
                    (f for f in reviewed if not f.field.startswith("conductor.")),
                )
                populate_conductor(project, reviewed)
                values = {
                    k: v
                    for k, v in project.model_dump(mode="json").items()
                    if v != old.get(k)
                } | values
        if action == "chat":
            values = chat_patch(message, old.get("affected_locations"))
        if action == "confirm":
            if (
                view["status"] != "confirmation"
                or not {"construction_start", "affected_locations"} <= values.keys()
            ):
                raise ValueError(
                    "Confirm the construction start and affected location count together."
                )
        elif view["status"] == "confirmation":
            raise ValueError("Complete intake confirmation first.")
        allowed = {
            "project_name",
            "project_number",
            "voltage_kv",
            "scope",
            "terrain",
            "circuit_structures",
            "transmission_scope_confirmed",
            "construction_start",
            "affected_locations",
            "project_type",
            "construction_finish",
            "complexity",
            "interface",
            "line_miles",
            "target_ifc",
            "materials",
            "material_scope_confirmed",
            "conductor",
            "engineers",
            "reviewers",
            "available_engineering_hours",
            "engineering_allocation",
            "qc_allocation",
            "available_from",
            "holidays",
            "phase_hours",
            "workload_range",
            "hour_adjustments",
            "adjustment_basis",
            "permitting",
            "hftd_tier",
            "outage_required",
            "outage_phases",
            "interface_complexity",
            "ice_cost_usd",
            "ice_basis",
            "permitting_deadline",
            "reviewed_design_deadlines",
            "design_preferences",
            "design_deadline_basis",
            "contracted_engineering",
            "stakeholders",
        }
        if action == "confirm" and reviewed_ids:
            allowed.update({"aa_risks", "aa_passages"})
        if action == "approve_conductor":
            selected = values.get("candidate")
            if selected not in view["context"]["conductor"]["approvable"]:
                raise ValueError(
                    "Choose an assessed, eligible conductor with completed technical screening."
                )
            baseline = old["conductor"]["current_material"]
            active = next(
                (i for i, m in enumerate(old["materials"]) if m["name"] == baseline),
                None,
            )
            replacement = Material.model_validate(values.get("material"))
            if replacement.specification != selected:
                raise ValueError(
                    "The material specification must match the approved candidate."
                )
            materials = list(old["materials"])
            if active is None and any(
                re.search(
                    r"\b(conductor|acss|acsr|aac|accc|accr)\b",
                    m["name"] + " " + m["specification"],
                    re.I,
                )
                for m in materials
            ):
                raise ValueError(
                    "Link the existing conductor material before replacing it."
                )
            if active is None:
                materials.append(replacement.model_dump(mode="json"))
            else:
                materials[active] = replacement.model_dump(mode="json")
            values = dict(
                materials=materials,
                conductor=old["conductor"]
                | dict(
                    selected=selected,
                    current_material=replacement.name,
                    allowance=values.get("allowance"),
                ),
            )
        elif action == "reforecast":
            if values or view.get("pending_change") or not view.get("plan"):
                raise Conflict(
                    "Reforecast a completed revision after resolving pending edits."
                )
            message = message or "Reforecast using the saved project inputs."
        elif action not in ("confirm", "edit", "chat"):
            raise ValueError("Unknown action.")
        if not values and action != "reforecast" or set(values) - allowed:
            raise ValueError("Unsupported project change.")
        if (
            action != "approve_conductor"
            and "conductor" in values
            and values["conductor"].get("selected") != old["conductor"]["selected"]
        ):
            raise ValueError("Use explicit conductor approval.")
        merged = old | values
        # A revised workload or scope needs a fresh allocation. An explicit reviewed allocation wins.
        if any(
            field in values and old.get(field) != values[field]
            for field in (
                "scope",
                "project_type",
                "interface",
                "affected_locations",
                "hour_adjustments",
                "conductor",
                "complexity",
            )
        ):
            if "phase_hours" not in values:
                merged["phase_hours"] = {}
            if "workload_range" not in values:
                merged["workload_range"] = None
        if "interface" in values:
            merged["interface_confirmed"] = bool(values["interface"])
        merged["confirmed_start"] = merged["construction_start"]
        project = ForecastProject.model_validate(merged)
        scope = line_scope(project.project_type)
        if (
            scope == "unsupported"
            or (scope != "supported" and not project.transmission_scope_confirmed)
            or not project.confirmed_start
            or not project.affected_locations
        ):
            raise ValueError(
                "Supply a supported T-Line scope, positive affected count and construction date."
            )
        changes = {
            k: {"before": old.get(k), "after": v}
            for k, v in project.model_dump(mode="json").items()
            if old.get(k) != v
        }
        rev = expected + 1
        with self.connection() as db:
            rules = json.loads(
                db.execute("SELECT rules FROM sessions WHERE id=?", (key,)).fetchone()[
                    0
                ]
            )
        rules = operational_rules(rules)
        idx = {m.name for m in project.materials}
        if (
            project.conductor.current_material
            and project.conductor.current_material not in idx
        ):
            raise ValueError("Link the baseline conductor to an existing material.")
        if action != "approve_conductor" and old["conductor"]["current_material"]:
            baseline = next(
                m
                for m in old["materials"]
                if m["name"] == old["conductor"]["current_material"]
            )
            active = next(
                (
                    m
                    for m in project.materials
                    if m.name == project.conductor.current_material
                ),
                None,
            )
            if baseline["specification"] and (
                active is None or active.specification != baseline["specification"]
            ):
                raise ValueError(
                    "Approve a conductor change to replace the specified baseline."
                )
        # The original intake retains every proposal. The planner gets reviewed model facts only.
        prior_evidence = (view.get("context") or {}).get("evidence", [])
        accepted_ids = set(reviewed_ids) | {
            f["evidence_id"] for f in prior_evidence if f.get("reason")
        }
        evidence = []
        for f in view["facts"]:
            if not f.get("reason"):
                evidence.append(f)
                continue
            field = f["field"]
            if (
                field in {"affected_locations", "construction_start"}
                and action == "confirm"
            ):
                if str(getattr(project, field)) == str(f["value"]):
                    accepted_ids.add(f["evidence_id"])
            if f["evidence_id"] not in accepted_ids:
                continue
            if field == "materials":
                current = any(m.name == f["value"] for m in project.materials)
            elif field in {"aa_risks", "aa_critical_paths"}:
                current = any(
                    r.evidence_id == f["evidence_id"] for r in project.aa_risks
                )
            elif field == "aa_timing_constraints":
                current = any(
                    r.evidence_id == f["evidence_id"] for r in project.aa_passages
                )
            elif field == "conductor.candidate":
                current = any(o.name == f["value"] for o in project.conductor.options)
            elif field == "conductor.baseline":
                current = any(
                    m.name == project.conductor.current_material
                    and m.specification == f["value"]
                    for m in project.materials
                )
            else:
                current = str(getattr(project, field)) == str(f["value"])
            if current:
                evidence.append(f | {"status": "confirmed"})
        context = calculate(
            project,
            date.fromisoformat(view["as_of"]),
            rules,
            self.history,
            evidence,
            rev,
        )
        prior_review = (view.get("context") or {}).get("engineer_review", {})
        context["engineer_review"] = dict(prior_review)
        context["engineer_review"].pop("contractor_ready", None)
        for field in values:
            context["engineer_review"][field] = dict(
                value=project.model_dump(mode="json")[field],
                actor="Local engineer",
                revision=rev,
                at=now(),
            )
        if project.conductor.selected:
            material = next(
                (
                    m
                    for m in project.materials
                    if m.name == project.conductor.current_material
                ),
                None,
            )
            if not material or material.specification != project.conductor.selected:
                raise ValueError(
                    "The approved conductor must match its active material."
                )
            if project.conductor.selected not in context["conductor"]["approvable"]:
                context["unknowns"].append(
                    "Reassess the approved conductor against the revised technical inputs."
                )
        context["material_assessment"] = material_assessment(context)
        context["material_verdict"] = context["material_assessment"]["summary"]
        context["risk_register"] = risk_register(context)
        context["conductor_finding"] = conductor_finding(context)
        prior_context = view.get("context") or {}
        if (
            action != "reforecast"
            and values
            and set(values)
            <= {
                "design_preferences",
                "contracted_engineering",
                "engineers",
                "reviewers",
                "available_from",
                "engineering_allocation",
                "qc_allocation",
                "holidays",
                "available_engineering_hours",
            }
            and view.get("plan")
        ):
            context["retained_plan"] = dict(
                proposal=view["plan"]["proposal"],
                mode=view["plan"]["mode"],
                revision=expected,
            )
        if (
            prior_context.get("kept_conductor")
            and prior_context.get("conductor") == context["conductor"]
        ):
            context["kept_conductor"] = True
        if project.phase_hours and view.get("plan"):
            context["previous_tasks"] = view["plan"]["proposal"]["tasks"]
            context["previous_walkdown_id"] = view["plan"]["proposal"].get(
                "walkdown_id", "walkdown"
            )
            context["previous_standards_id"] = view["plan"]["proposal"].get(
                "standards_id"
            )
        elif project.phase_hours and view.get("context", {}):
            context["previous_tasks"] = view["context"].get("previous_tasks", [])
            for field in ("previous_walkdown_id", "previous_standards_id"):
                if field in view["context"]:
                    context[field] = view["context"][field]
        if project.phase_hours and not context["blockers"]:
            # Validate the engineer's task edits before committing this revision.
            schedule(context, offline(context))
        events = [
            dict(
                stage="Engineer review",
                inputs=values
                | ({"reviewed_fact_ids": reviewed_ids} if reviewed_ids else {}),
                output={"changes": changes, "actor": "Local engineer", "at": now()},
            ),
            dict(stage="Reference register", inputs=rules["digests"], output=rules),
            dict(
                stage="Conductor assessment",
                inputs=project.conductor.model_dump(),
                output=context["conductor"],
            ),
            dict(
                stage="Material feasibility",
                inputs=project.model_dump(mode="json")["materials"],
                output=context["materials"],
            ),
        ]
        if context["blockers"]:
            events.append(
                dict(
                    stage="Procurement clarification",
                    inputs={"revision": rev},
                    output=context["blockers"],
                )
            )
        else:
            events.extend(
                [
                    dict(
                        stage="Historical comparison",
                        inputs={
                            "project": project.historical_project().model_dump(
                                mode="json"
                            )
                        },
                        output=context["history"],
                    ),
                    dict(
                        stage="Engineering hours",
                        inputs={
                            "confirmed_count": project.affected_locations,
                            "work_type": project.interface,
                        },
                        output=context["hours"],
                    ),
                    dict(
                        stage="Schedule guardrails",
                        inputs={
                            "construction_start": merged["confirmed_start"],
                            "complexity": project.complexity,
                        },
                        output=context["guardrails"],
                    ),
                    dict(
                        stage="Planning context saved",
                        inputs={"revision": rev},
                        output={"context_revision": rev},
                    ),
                ]
            )
        status = "blocked" if context["blockers"] else "context"
        text = review_message(context, view.get("context"))
        if (
            automatic
            and status == "context"
            and not (
                context["conductor"]["recommendation"]
                and not project.conductor.selected
            )
        ):
            text = ""
        elif view.get("chat_model"):
            updated = view | dict(
                context=context, project=context["project"], status=status, plan=None
            )
            try:
                reply = self.conversation.reply(
                    updated,
                    "Explain the calculated result of the change just saved. Intake is complete. If a material question is open, ask only the highest-priority one.",
                    update=view.get("context") or {},
                )
                text = reply.answer
            except ChatUnavailable as exc:
                text = f"{exc}\n\nLocal calculation results:\n{text}"
            except (ValueError, KeyError, IndexError, OSError):
                text = (
                    "OpenAI could not return a usable response. Local calculation results:\n"
                    + text
                )
        messages = [
            *view["messages"],
            dict(
                role="engineer",
                text=message
                or (
                    "Confirmed intake."
                    if action == "confirm"
                    else "Updated " + ", ".join(values)
                ),
            ),
            *([dict(role="assistant", text=text)] if text else []),
        ]
        payload = dict(
            id=key,
            revision=rev,
            synthetic_chat=view.get("synthetic_chat", False),
            status=status,
            project=project.model_dump(mode="json"),
            context=context,
            plan=None,
            pdf_hash=None,
            accepted=None,
            changes=changes,
            warnings=view["warnings"],
            events=events,
            messages=messages,
        )
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT payload FROM revisions WHERE session=? AND revision=?",
                (key, expected),
            ).fetchone()
            if prior and json.loads(prior[0])["messages"] != view["messages"]:
                raise Conflict(
                    "The conversation changed. Reopen it before applying the revision."
                )
            if not db.execute(
                "UPDATE sessions SET latest=?,name=? WHERE id=? AND latest=?",
                (rev, project.project_name or view["filename"], key, expected),
            ).rowcount:
                raise Conflict("Another change was saved first.")
            db.execute(
                "INSERT INTO revisions VALUES(?,?,?,NULL)",
                (key, rev, json.dumps(payload)),
            )
        return self.get(key, rev)

    def generate(self, key, rev):
        view = self.get(key, rev)
        if view["status"] != "context" or view["latest"] != rev:
            raise Conflict("Generate the current saved planning context.")
        context = view["context"]
        if "format_version" not in context["rules"]:
            context = context | {
                "rules": operational_rules(context["rules"]),
                "hours": context["hours"] | {"source": "Session workload rules"},
                "guardrails": context["guardrails"]
                | {"source": "Session scheduling rules"},
            }
        if "contractor_ready" in context["project"]:
            context["project"].pop("contractor_ready")
            context.get("engineer_review", {}).pop("contractor_ready", None)
            context["unknowns"] = [
                u
                for u in context["unknowns"]
                if u
                != "Confirm contractor availability and the contracting dependency."
            ]
            if context["project"]["contracted_engineering"]:
                context["unknowns"].append(contracting_condition(context["rules"]))
        assessment = context["conductor"]
        if assessment["recommendation"] and not assessment["selected"]:
            context["kept_conductor"] = True
            context["conductor_finding"] = (
                f"The engineer retained the current specification after reviewing {assessment['recommendation']}."
            )
        plan = make_plan(
            context, self.conversation if view.get("chat_model") else None, view
        )
        pdf = build_pdf(context, plan, view["filename"])
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                db.execute("SELECT latest FROM sessions WHERE id=?", (key,)).fetchone()[
                    0
                ]
                != rev
            ):
                raise Conflict("A later revision is current.")
            payload = json.loads(
                db.execute(
                    "SELECT payload FROM revisions WHERE session=? AND revision=?",
                    (key, rev),
                ).fetchone()[0]
            )
            if payload["status"] == "context":
                if payload.get("pending_change"):
                    raise Conflict(
                        "Apply or dismiss the proposed change before planning."
                    )
                if context.get("kept_conductor"):
                    payload["context"]["kept_conductor"] = True
                    payload["context"]["conductor_finding"] = context[
                        "conductor_finding"
                    ]
                payload.update(
                    plan=plan, pdf_hash=sha256(pdf).hexdigest(), status="draft"
                )
                payload["messages"].append(
                    dict(
                        role="assistant",
                        text=plan.get("summary", {}).get("review_focus")
                        or (
                            f"Your forecast is ready for review. Estimated engineering effort: {context['hours']['total']:g} hours. "
                            + (
                                f"Forecast IFC: {plan['schedule']['forecast_ifc']} under the staffing and schedule assumptions in the report."
                                if plan["schedule"].get("forecast_ifc")
                                else "The report identifies the inputs still needed to date IFC."
                            )
                            + (
                                " This draft uses the offline planning scenario."
                                if plan["mode"] == "Offline planning scenario"
                                else ""
                            )
                        ),
                    )
                )
                payload["events"].append(
                    dict(
                        stage="Planning and validation",
                        inputs={"context_revision": rev},
                        output=plan,
                    )
                )
                payload["events"].append(
                    dict(
                        stage="Critical path and risk checks",
                        inputs={"revision": rev},
                        output=plan["schedule"]["risk_register"],
                    )
                )
                payload["events"].append(
                    dict(
                        stage="Forecast PDF",
                        inputs={"revision": rev},
                        output={"sha256": payload["pdf_hash"], "bytes": len(pdf)},
                    )
                )
                db.execute(
                    "UPDATE revisions SET payload=?,pdf=? WHERE session=? AND revision=?",
                    (json.dumps(payload), pdf, key, rev),
                )
        return self.get(key)

    def accept(self, key, revision, digest):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT r.payload,r.pdf FROM revisions r JOIN sessions s ON r.session=s.id AND r.revision=s.latest WHERE s.id=? AND r.revision=?",
                (key, revision),
            ).fetchone()
            if not row:
                raise Conflict("Review the current revision.")
            view = json.loads(row[0])
            if (
                view["status"] != "draft"
                or not row[1]
                or sha256(row[1]).hexdigest() != digest
            ):
                raise Conflict("Approval must identify the exact current draft PDF.")
            if "risk_register" not in view["plan"]["schedule"]:
                raise Conflict(
                    "Reforecast this draft to verify its current schedule and risks before approval."
                )
            if (
                view["plan"]["schedule"]["findings"]
                or view["plan"]["schedule"].get("material_assessment", {}).get("status")
                in {"infeasible", "conditional_miss", "unknown"}
                or view.get("pending_change")
                or view["context"]["blockers"]
                or any(
                    m["status"] not in ("confirmed", "conditional")
                    for m in view["context"]["materials"]
                )
            ):
                raise ValueError(
                    "Resolve open schedule, capacity and material conditions before approval."
                )
            view.update(
                status="accepted",
                accepted=dict(at=now(), actor="Local engineer", pdf_hash=digest),
            )
            view["events"].append(
                dict(
                    stage="Engineer approval",
                    inputs={"revision": revision},
                    output=view["accepted"],
                )
            )
            view["messages"].append(
                dict(
                    role="engineer", text=f"Accepted forecast PDF revision {revision}."
                )
            )
            db.execute(
                "UPDATE revisions SET payload=? WHERE session=? AND revision=?",
                (json.dumps(view), key, revision),
            )
        return self.get(key)
