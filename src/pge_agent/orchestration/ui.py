"""Streamlit views for the durable forecasting workflow."""

import json
from datetime import date
from uuid import uuid4

import pymupdf
import streamlit as st

from .forms import edit_field
from .sessions import SessionStore
from .state import ActiveBlocker, ActiveReview, BlockerSubmission, ConfirmationSubmission, ReviewSubmission


def show_context(checkpoint):
    results = checkpoint.results
    if results.hours and results.hours.data:
        data = results.hours.data
        st.metric("Engineering hours", f"{data.expected:g}" if data.expected is not None else "Unavailable")
        st.caption(data.labor_scope)
    if results.historical and results.historical.comparables:
        with st.expander("Historical comparisons"):
            for sample in results.historical.comparables:
                st.write(sample.project_id, sample.rationale)
    if results.guardrails and results.guardrails.data and results.guardrails.data.deadlines:
        st.dataframe([
            row.model_dump(mode="json", include={"milestone_id", "requested", "latest", "internal_target"})
            for row in results.guardrails.data.deadlines
        ], hide_index=True)
    for name in ("rules", "material", "conductor", "historical", "hours", "guardrails", "schedule", "validation"):
        result = getattr(results, name)
        if result:
            for finding in getattr(result, "findings", []):
                if finding.severity != "blocker":
                    st.warning(f"{finding.rule_id} · {finding.message}")
            for limitation in result.limitations:
                st.caption(limitation)
    for label, result in (("Material feasibility", results.material), ("Conductor assessment", results.conductor)):
        if result and result.data:
            with st.expander(label):
                st.write(result.data.model_dump(mode="json"))
    if results.schedule and results.schedule.data:
        with st.expander("Calculated schedule", expanded=True):
            st.write(results.schedule.data.milestones)
            st.write(results.schedule.data.capacity_hours_per_week)
    if checkpoint.risks:
        with st.expander("Risks and corrective actions", expanded=True):
            for risk in checkpoint.risks:
                st.write(risk.description)
                st.caption(risk.mitigation)
    for message in checkpoint.diagnostics:
        st.warning(message)


def blocker_form(sessions, view):
    prompt = view.interrupt
    for finding in prompt.findings:
        st.error(f"{finding.rule_id} · {finding.message}")
        if finding.expected is not None or finding.observed is not None:
            st.write(f"Expected {finding.expected or 'unknown'} · Observed {finding.observed or 'unknown'}")
        for option in finding.resolution_options:
            st.write(option)
    with st.form(f"forecast-blocker-{prompt.interrupt_id}"):
        reviewer = st.text_input("Reviewing engineer")
        reason = st.text_input("Reason for the correction")
        start = st.date_input("Replacement construction start", value=None) if prompt.can_change_start else None
        confirmed = st.checkbox("I confirm the replacement construction start.") if prompt.can_change_start else False
        materials = {}
        for material_id, fields in prompt.material_fields.items():
            st.write(material_id)
            patch = {}
            for field in fields:
                label = field.replace("_", " ").title()
                key = f"{prompt.interrupt_id}-{material_id}-{field}"
                if field in {"reserved", "in_stock"}:
                    choice = st.selectbox(label, [None, True, False], key=key,
                                          format_func=lambda value: {None: "Unchanged", True: "Yes", False: "No"}[value])
                elif field in {"actual_order", "planned_order", "confirmed_delivery", "lead_as_of"}:
                    choice = st.date_input(label, value=None, key=key)
                elif field == "lead_weeks":
                    choice = st.number_input(label, value=None, min_value=0.0, key=key)
                else:
                    choice = st.text_input(label, key=key).strip() or None
                if choice is not None:
                    patch[field] = choice
            if patch:
                materials[material_id] = patch
        changes = {}
        before = view.checkpoint.project.model_dump(mode="json")
        try:
            for path in prompt.editable_paths:
                old = (before["conductor"] or {}).get(path.split(".")[1]) if path.startswith("conductor.") else before[path]
                new = edit_field(path, old, f"{prompt.interrupt_id}-{path}")
                if new != old and not (old is None and new in ({}, [])):
                    changes[path] = new
        except ValueError as exc:
            st.error(str(exc))
            st.form_submit_button("Check corrected blocker inputs")
            return
        count_ok = st.checkbox("I confirm the corrected affected count.") if "affected_locations" in prompt.editable_paths else False
        type_ok = st.checkbox("I confirm the corrected work type.") if "interface" in prompt.editable_paths else False
        correct = st.form_submit_button("Apply corrections and recheck")
        retry = st.form_submit_button("Recheck current inputs")
        diagnostic = st.form_submit_button("Save blocked diagnostic and stop")
        if correct or retry or diagnostic:
            try:
                sessions.resume(view.checkpoint.session_id, BlockerSubmission(
                    submission_id=uuid4(), expected_revision=prompt.revision,
                    interrupt_id=prompt.interrupt_id, actor=reviewer, reason=reason,
                    action="correct" if correct else "recheck" if retry else "save_diagnostic",
                    construction_start=start, confirm_construction_start=confirmed, materials=materials,
                    changes=changes, confirm_count=count_ok, confirm_interface=type_ok,
                ))
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


def forecast_session(store, project, documents, evidence, demo):
    sessions = SessionStore(store.root)
    st.subheader("Forecast session")
    st.caption("Review AA inputs and save your confirmation locally.")
    uploaded = st.file_uploader("AA PDF for a forecast session", type=["pdf"], key="session-aa")
    if st.button("Start forecast session"):
        try:
            started = (
                sessions.start_aa(uploaded.getvalue(), uploaded.name, as_of=date.today())
                if uploaded
                else sessions.start(
                    project, as_of=date.today(), demo=demo,
                    document_hashes=tuple(d.sha256 for d in documents), evidence=tuple(evidence),
                )
            )
            st.session_state.forecast_session_id = str(started.checkpoint.session_id)
        except (ValueError, OSError) as exc:
            st.error(str(exc))

    with st.form("reopen-forecast-session"):
        session_id = st.text_input("Saved forecast session ID")
        if st.form_submit_button("Reopen forecast session"):
            try:
                reopened = sessions.inspect(session_id.strip())
                st.session_state.forecast_session_id = str(reopened.checkpoint.session_id)
            except (ValueError, KeyError):
                st.error("Enter the ID of a saved forecast session.")

    active_id = st.session_state.get("forecast_session_id")
    if not active_id:
        return
    view = sessions.inspect(active_id)
    checkpoint = view.checkpoint
    st.code(active_id, language=None)
    st.caption(f"Session ID · Revision {checkpoint.revision}")
    if checkpoint.demo:
        st.info("Synthetic demonstration session.")
    if checkpoint.scope_status == "confirmed":
        with st.expander("Reviewed Group 1 project request"):
            history_project = checkpoint.project.historical_project()
            st.code(history_project.input_identity(), language=None)
            st.download_button("Download Group 1 request", history_project.model_dump_json(indent=2),
                               "group1-project.json", "application/json")
    if checkpoint.aa_filename:
        st.write(checkpoint.aa_filename)
    if checkpoint.project.project_name:
        st.write(checkpoint.project.project_name)
    for warning in checkpoint.intake_warnings:
        st.warning(warning)
    with st.expander("AA source evidence"):
        for item in checkpoint.evidence:
            if item.origin == "document":
                st.text(f"{item.field.replace('_', ' ').title()} · Page {item.page}")
                st.text(item.original_text)

    if view.status == "unsupported_scope":
        st.warning(f"The AA identifies a {checkpoint.project.project_type} project. "
                   "The available forecasting workflow supports transmission-line projects.")
        return
    if checkpoint.draft_reports:
        report_downloads(sessions, view)
    if view.status == "finalized":
        acceptance = checkpoint.acceptance
        st.success(f"Revision {acceptance.revision} accepted by {acceptance.actor}.")
        with st.expander("Start a revision from this accepted report"):
            review_form(sessions, view, amendment=ActiveReview(
                revision=acceptance.revision, report=checkpoint.draft_reports[-1], acceptance_allowed=False,
                interrupt_id=f"amend-{acceptance.pdf}",
            ))
        return
    if isinstance(view.interrupt, ActiveReview):
        st.success("Construction start and affected locations confirmed.")
        show_context(checkpoint)
        review_form(sessions, view)
        return
    if view.status == "ready":
        st.success("Construction start and affected locations confirmed.")
        st.write(f"Construction start {checkpoint.project.construction_start:%Y-%m-%d}")
        st.write(f"Affected locations {checkpoint.project.affected_locations}")
        st.info("Forecast inputs assembled. Schedule generation and final validation are pending.")
        show_context(checkpoint)
        return
    if view.status == "diagnostic":
        st.warning("Forecast stopped with a diagnostic.")
        show_context(checkpoint)
        if not view.recovery_note:
            return
    if isinstance(view.interrupt, ActiveBlocker):
        blocker_form(sessions, view)
        return
    if view.interrupt is None:
        st.info("The session is processing." if view.status == "running" else view.recovery_note or "The session requires recovery.")
        if st.button("Recover forecast execution"):
            try:
                sessions.recover(active_id)
                st.rerun()
            except (ValueError, OSError) as exc:
                st.error(str(exc))
        return

    prompt = view.interrupt
    circuit = prompt.circuit_structures
    st.write(f"Total circuit structures {circuit if circuit is not None else 'unknown'}")
    with st.form(f"forecast-confirm-{prompt.interrupt_id}"):
        reviewer = st.text_input("Confirming engineer")
        start = st.date_input("Current construction start", value=prompt.construction_start)
        count = st.number_input(
            "Affected locations", min_value=1, step=1,
            value=prompt.affected_locations if prompt.affected_locations else None,
        )
        kind = None
        if "project_type" in prompt.allowed_fields:
            kind = st.selectbox(
                "Project type",
                ["Transmission line", "Pole replacement", "Reconductor", "Line rebuild"],
                index=None,
            )
        confirmed = st.checkbox("I confirm the current construction start and affected location count shown above.")
        if st.form_submit_button("Save forecast confirmation"):
            if not confirmed:
                st.error("Confirm both values before saving.")
            elif start is None or count is None:
                st.error("Enter a construction start and affected location count.")
            else:
                try:
                    sessions.resume(active_id, ConfirmationSubmission(
                        submission_id=uuid4(),
                        expected_revision=prompt.revision,
                        interrupt_id=prompt.interrupt_id,
                        actor=reviewer,
                        construction_start=start,
                        affected_locations=count,
                        project_type=kind,
                    ))
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))


def output_changes(old, new):
    rows = []
    def compare(path, left, right):
        if left == right:
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(left.keys() | right.keys()):
                compare(f"{path}.{key}", left.get(key), right.get(key))
        else:
            rows.append({"Output": path, "Before": json.dumps(left), "After": json.dumps(right)})
    for name in ("material", "conductor", "hours", "guardrails", "schedule", "validation"):
        left = old["session"]["results"].get(name) or {}
        right = new["session"]["results"].get(name) or {}
        for field in ("status", "data", "findings"):
            compare(f"{name}.{field}", left.get(field), right.get(field))
    compare("risks", old["assessment"]["forecast"]["risks"], new["assessment"]["forecast"]["risks"])
    compare("engineer risk notes", old["assessment"]["project"]["engineer_risks"], new["assessment"]["project"]["engineer_risks"])
    return rows


def report_downloads(sessions, view):
    checkpoint = view.checkpoint
    revisions = {report.revision: report for report in checkpoint.draft_reports}
    with st.expander("Saved reports and revision changes"):
        revision = st.selectbox(
            "Report revision", sorted(revisions, reverse=True),
            key=f"forecast-report-{checkpoint.session_id}-{checkpoint.revision}",
        )
        report = revisions[revision]
        for extension, media, available in (
            ("pdf", "application/pdf", report.pdf),
            ("html", "text/html", report.html),
            ("json", "application/json", report.json_sha256),
        ):
            if not available:
                continue
            try:
                data = sessions.artifact(checkpoint.session_id, revision, extension)
            except (ValueError, OSError) as exc:
                st.warning(str(exc))
                continue
            st.download_button(
                f"Download {extension.upper()}", data, f"forecast-revision-{revision}.{extension}", media,
                key=f"forecast-download-{checkpoint.session_id}-{revision}-{extension}",
            )
        if report.pdf and st.toggle("Preview the saved PDF", key=f"forecast-preview-{checkpoint.session_id}-{revision}"):
            try:
                data = sessions.artifact(checkpoint.session_id, revision, "pdf")
                with pymupdf.open(stream=data, filetype="pdf") as document:
                    page = st.selectbox(
                        "Report page", range(1, len(document) + 1),
                        key=f"forecast-page-{checkpoint.session_id}-{revision}",
                    )
                    st.image(document[page - 1].get_pixmap().tobytes("png"))
            except (ValueError, OSError) as exc:
                st.warning(str(exc))
        preceding = [r for r in revisions if r < revision]
        if preceding:
            previous = max(preceding)
            try:
                old = json.loads(sessions.artifact(checkpoint.session_id, previous, "json"))
                new = json.loads(sessions.artifact(checkpoint.session_id, revision, "json"))
                changes = output_changes(old, new)
                st.caption(f"Forecast output changes from draft {previous} to {revision}")
                if changes:
                    st.dataframe(changes, hide_index=True)
                else:
                    st.write("Forecast outputs are unchanged.")
            except (ValueError, OSError) as exc:
                st.warning(str(exc))
        event = next((row for row in checkpoint.revisions if row.revision == revision), None)
        if event:
            st.caption(f"Changes from revision {event.parent_revision} · {event.actor}")
            if event.reason:
                st.write(event.reason)
            st.dataframe([
                {"Field": field, "Before": json.dumps(old), "After": json.dumps(new)}
                for field, (old, new) in event.changes.items()
            ], hide_index=True)


def review_form(sessions, view, amendment=None):
    prompt = amendment or view.interrupt
    project = view.checkpoint.project
    prior = project.model_dump(mode="json")
    if prompt.report.pdf:
        st.caption(f"Review revision {prompt.revision} · PDF {prompt.report.pdf[:12]}")
    if amendment is None and not prompt.acceptance_allowed:
        st.warning("Engineering validation or a reviewable PDF is incomplete. You can revise the draft.")
    if prompt.report.integrity_errors is None:
        st.warning("This saved draft predates report integrity checks. Revalidate the current inputs to generate a checked draft.")
    for error in prompt.report.integrity_errors or []:
        st.error(error)
    with st.form(f"forecast-review-{prompt.interrupt_id}"):
        actor = st.text_input("Forecast reviewer")
        start = st.date_input("Construction start", value=project.construction_start)
        count = st.number_input("Forecast affected locations", min_value=1, step=1, value=project.affected_locations)
        work_types = [None, "transmission", "distribution", "distribution_fiber"]
        work_labels = {
            None: "Provisional", "transmission": "Transmission only",
            "distribution": "Transmission and distribution",
            "distribution_fiber": "Transmission, distribution, and fiber",
        }
        interface = st.selectbox(
            "Forecast work type", work_types, index=work_types.index(project.interface), format_func=work_labels.get
        )
        levels = [None, "standard", "high", "very_high"]
        complexity = st.selectbox("Forecast complexity", levels, index=levels.index(project.complexity))
        risks = st.text_area("Forecast risks", "\n".join(project.engineer_risks))
        core = {
            "construction_start": start.isoformat() if start else None,
            "affected_locations": count,
            "interface": interface,
            "complexity": complexity,
            "engineer_risks": [line.strip() for line in risks.splitlines() if line.strip()],
        }
        groups = {
            "Scope and engineering": ("project_name", "project_type", "scope", "voltage_kv", "line_miles", "target_ifc", "terrain",
                                      "hftd_tier", "permitting", "outage_required", "idle_facility_removal", "extra_context"),
            "Stakeholders and contracting": ("stakeholders", "contracted_engineering"),
            "Staffing and effort budget": ("staff_resources", "available_engineering_hours"),
            "Materials and proposed milestones": ("materials", "proposed_milestones"),
            "Conductor assessment inputs": ("conductor",),
            "Risk register": ("risk_register",),
        }
        advanced_changes = {}
        try:
            for title, fields in groups.items():
                with st.expander(title):
                    for field in fields:
                        advanced_changes[field] = edit_field(field, prior[field], f"{prompt.interrupt_id}-{field}")
        except ValueError as exc:
            st.error(str(exc))
            # Render a submit control so the engineer can correct an invalid table cell.
            st.form_submit_button("Check corrected inputs")
            return
        confirm_start = st.checkbox("I confirm any changed construction start.")
        confirm_count = st.checkbox("I confirm any changed affected location count.")
        confirm_interface = st.checkbox("I confirm any changed work type.")
        reason = st.text_input("Reason for the forecast changes")
        preview = st.form_submit_button("Preview forecast changes")
        revise = st.form_submit_button("Submit changes and reforecast")
        recheck = st.form_submit_button("Revalidate current inputs") if amendment is None else False
        accept = st.form_submit_button("Accept this PDF", disabled=not prompt.acceptance_allowed)
        if not any((preview, revise, recheck, accept)):
            return
        try:
            changes = {
                field: value for field, value in {**advanced_changes, **core}.items() if prior[field] != value
            }
            if preview:
                st.dataframe([
                    {"Field": field, "Before": json.dumps(prior[field]), "After": json.dumps(value)}
                    for field, value in changes.items()
                ], hide_index=True) if changes else st.info("No forecast inputs changed.")
                return
            submit = sessions.amend if amendment else sessions.resume
            submit(view.checkpoint.session_id, ReviewSubmission(
                submission_id=uuid4(), expected_revision=prompt.revision, interrupt_id=prompt.interrupt_id,
                actor=actor, action="accept" if accept else "recheck" if recheck else "revise", changes=changes,
                report_pdf_sha256=prompt.report.pdf, reason=reason or None,
                confirm_start=confirm_start, confirm_count=confirm_count, confirm_interface=confirm_interface,
            ))
            st.rerun()
        except (ValueError, OSError) as exc:
            st.error(str(exc))
