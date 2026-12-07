"""Streamlit views for the durable forecasting workflow."""

import json
from datetime import date
from uuid import uuid4

import pymupdf
import streamlit as st

from .review import EDITABLE_FIELDS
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
    if not prompt.can_change_start and not prompt.material_fields:
        st.info("The finding needs a Group 2 resolution before planning can continue.")
        return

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
        if st.form_submit_button("Recheck engineering blocker"):
            try:
                sessions.resume(view.checkpoint.session_id, BlockerSubmission(
                    submission_id=uuid4(), expected_revision=prompt.revision,
                    interrupt_id=prompt.interrupt_id, actor=reviewer, reason=reason,
                    construction_start=start, confirm_construction_start=confirmed, materials=materials,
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
        st.warning("Forecast context is incomplete.")
        show_context(checkpoint)
        return
    if isinstance(view.interrupt, ActiveBlocker):
        blocker_form(sessions, view)
        return
    if view.interrupt is None:
        st.info("The session is processing." if view.status == "running" else "The session requires recovery.")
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
        extras = {field: prior[field] for field in sorted(EDITABLE_FIELDS - core.keys())}
        advanced = st.text_area("Milestones, staffing, materials and other engineering inputs (JSON)",
                                json.dumps(extras, indent=2))
        confirm_start = st.checkbox("I confirm any changed construction start.")
        confirm_count = st.checkbox("I confirm any changed affected location count.")
        confirm_interface = st.checkbox("I confirm any changed work type.")
        reason = st.text_input("Reason for the forecast changes")
        preview = st.form_submit_button("Preview forecast changes")
        revise = st.form_submit_button("Submit changes and reforecast")
        accept = st.form_submit_button("Accept this PDF", disabled=not prompt.acceptance_allowed)
        if not any((preview, revise, accept)):
            return
        try:
            advanced_changes = json.loads(advanced)
            if not isinstance(advanced_changes, dict) or advanced_changes.keys() - extras.keys():
                raise ValueError("Use the listed fields for advanced engineering inputs.")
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
                actor=actor, action="accept" if accept else "revise", changes=changes,
                report_pdf_sha256=prompt.report.pdf, reason=reason or None,
                confirm_start=confirm_start, confirm_count=confirm_count, confirm_interface=confirm_interface,
            ))
            st.rerun()
        except (ValueError, OSError) as exc:
            st.error(str(exc))
