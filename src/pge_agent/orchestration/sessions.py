"""Shared backend for starting, inspecting, and resuming a forecast session."""

from contextlib import contextmanager
from datetime import date
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

from filelock import FileLock, Timeout
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from langsmith import tracing_context

from ..contracts.common import EvidenceItem
from ..models import ProjectRecord
from ..providers.group2.client import ComponentError
from ..demo import NORTH_VALLEY_DEMO_SHA
from ..storage import RunStore
from .blockers import make_blocker_prompt, revise_blocker
from .graph import build_graph, validate_scope_submission
from .review import invalidate_derived, revised_project, review_prompt, validate_review
from .state import (
    ActiveBlocker, ActiveInterrupt, ActiveReview, BlockerSubmission, ConfirmationSubmission,
    ReviewSubmission, SessionCheckpoint, SessionProject, SessionView,
)


class SessionConflict(ValueError):
    """The requested operation conflicts with current or in-flight session state."""


class SessionStore:
    def __init__(self, root: str | Path | None = None, *, engineering=None, retriever=None):
        self.runs = RunStore(root)
        self.engineering = engineering
        self.retriever = retriever
        self.db = self.runs.root / "checkpoints.sqlite3"
        self.locks = self.runs.root / "session-locks"
        self.locks.mkdir(exist_ok=True)

    @contextmanager
    def _execution_lock(self, session_id: UUID):
        lock = FileLock(self.locks / f"{session_id}.lock", timeout=0)
        try:
            lock.acquire()
        except Timeout as exc:
            raise SessionConflict("The session is already executing.") from exc
        try:
            yield
        finally:
            lock.release()

    @contextmanager
    def _open_graph(self, session_id: UUID):
        with SqliteSaver.from_conn_string(str(self.db)) as saver, tracing_context(enabled=False):
            graph = build_graph(self.runs, self.engineering, self.retriever).compile(checkpointer=saver)
            yield graph, {"configurable": {"thread_id": str(session_id)}, "recursion_limit": 40}

    @staticmethod
    def _view(graph, config) -> SessionView:
        snapshot = graph.get_state(config)
        if "session" not in snapshot.values:
            raise KeyError(config["configurable"]["thread_id"])
        checkpoint = SessionCheckpoint.model_validate(snapshot.values["session"])
        if any(task.error for task in snapshot.tasks):
            failed = ", ".join(task.name for task in snapshot.tasks if task.error)
            return SessionView(checkpoint=checkpoint, status="error", recovery_note=f"Execution stopped at {failed}. Recovery retries the saved task.")
        if snapshot.interrupts:
            pause, = snapshot.interrupts
            payload = {**pause.value, "interrupt_id": pause.id}
            if payload["kind"] == "engineering_blocker":
                return SessionView(
                    checkpoint=checkpoint, status="awaiting_blocker_resolution",
                    interrupt=ActiveBlocker(**make_blocker_prompt(checkpoint).model_dump(), interrupt_id=pause.id),
                )
            if payload["kind"] == "draft_review":
                return SessionView(
                    checkpoint=checkpoint, status="awaiting_review",
                    interrupt=ActiveReview(**review_prompt(checkpoint).model_dump(), interrupt_id=pause.id),
                )
            return SessionView(
                checkpoint=checkpoint, status="awaiting_initial_confirmation", interrupt=ActiveInterrupt.model_validate(payload)
            )
        if checkpoint.acceptance is not None:
            return SessionView(checkpoint=checkpoint, status="finalized")
        if checkpoint.blocked_diagnostic:
            return SessionView(checkpoint=checkpoint, status="diagnostic")
        if checkpoint.scope_status == "unsupported":
            return SessionView(checkpoint=checkpoint, status="unsupported_scope")
        status = "running" if snapshot.next else "ready" if checkpoint.context_ready else "diagnostic"
        recoverable = status == "diagnostic" and any(
            "(provider_error)" in message or "provider could not load" in message for message in checkpoint.diagnostics
        )
        note = "Retry provider calls using the saved confirmed inputs." if recoverable else None
        return SessionView(checkpoint=checkpoint, status=status, recovery_note=note)

    def start(
        self,
        project: ProjectRecord,
        *,
        as_of: date,
        document_hashes: tuple[str, ...] = (),
        evidence: tuple[EvidenceItem, ...] = (),
        demo: bool = False,
    ) -> SessionView:
        if demo and (any(d != NORTH_VALLEY_DEMO_SHA for d in document_hashes) or any(
            e.origin == "document" and e.document_id != NORTH_VALLEY_DEMO_SHA for e in evidence
        )):
            raise ValueError("Demo sessions require synthetic sources.")
        session_id = uuid4()
        source = SessionProject.model_validate(project.model_dump(mode="json"))
        reviewed = source.model_copy(update={"confirmed_start": None})
        checkpoint = SessionCheckpoint(
            session_id=session_id,
            source_project=source,
            project=reviewed,
            as_of=as_of,
            document_hashes=list(document_hashes),
            evidence=list(evidence),
            demo=demo,
        )
        return self._start(checkpoint)

    def start_aa(self, data: bytes, filename: str, *, as_of: date) -> SessionView:
        if len(data) > 20 * 1024 * 1024 or not data.startswith(b"%PDF-"):
            raise ValueError("Select an AA PDF no larger than 20 MB.")
        path = self.runs.save_document(data)
        return self._start(SessionCheckpoint(
            session_id=uuid4(),
            source_project=SessionProject(),
            project=SessionProject(),
            document_hashes=[path.stem],
            aa_filename=Path(filename).name,
            as_of=as_of,
        ))

    @staticmethod
    def _invoke(graph, state, config, *, durability):
        try:
            graph.invoke(state, config, durability=durability)
        except ComponentError as exc:
            if exc.kind != "provider_error":
                raise
            # LangGraph retains the failed task. Recovery retries that node with its saved inputs.

    def _start(self, checkpoint: SessionCheckpoint) -> SessionView:
        session_id = checkpoint.session_id
        with self._execution_lock(session_id), self._open_graph(session_id) as (graph, config):
            self._invoke(graph, {"session": checkpoint.model_dump(mode="json")}, config, durability="sync")
            return self._view(graph, config)

    def inspect(self, session_id: UUID | str) -> SessionView:
        with self._open_graph(UUID(str(session_id))) as (graph, config):
            return self._view(graph, config)

    def resume(
        self, session_id: UUID | str, submission: ConfirmationSubmission | BlockerSubmission | ReviewSubmission
    ) -> SessionView:
        session_id = UUID(str(session_id))
        submission = type(submission).model_validate(submission.model_dump(mode="json", exclude_unset=True))
        with self._execution_lock(session_id), self._open_graph(session_id) as (graph, config):
            view = self._view(graph, config)
            current = view.checkpoint
            if any(event.submission_id == submission.submission_id for event in current.revisions):
                raise SessionConflict("This submission has already been applied.")
            if current.revision != submission.expected_revision:
                raise SessionConflict("The session revision has changed. Reopen the current session.")
            if view.interrupt is None or view.interrupt.interrupt_id != submission.interrupt_id:
                raise SessionConflict("This interrupt is no longer current.")
            if isinstance(view.interrupt, ActiveBlocker) and isinstance(submission, BlockerSubmission):
                revise_blocker(current, view.interrupt, submission)
            elif isinstance(view.interrupt, ActiveInterrupt) and isinstance(submission, ConfirmationSubmission):
                validate_scope_submission(view.interrupt, submission)
            elif isinstance(view.interrupt, ActiveReview) and isinstance(submission, ReviewSubmission):
                validate_review(current, view.interrupt, submission)
                if submission.action == "accept":
                    self._read_artifact(submission.report_pdf_sha256, "pdf")
            else:
                raise SessionConflict("The submission does not match the active form.")
            self._invoke(graph, 
                Command(resume={submission.interrupt_id: submission.model_dump(mode="json", exclude_unset=True)}),
                config,
                durability="sync",
            )
            return self._view(graph, config)

    def amend(self, session_id: UUID | str, submission: ReviewSubmission) -> SessionView:
        session_id = UUID(str(session_id))
        submission = ReviewSubmission.model_validate(submission.model_dump(mode="json"))
        with self._execution_lock(session_id), self._open_graph(session_id) as (graph, config):
            view = self._view(graph, config)
            checkpoint = view.checkpoint
            acceptance = checkpoint.acceptance
            if (
                view.status != "finalized" or acceptance is None or submission.action != "revise"
                or submission.expected_revision != checkpoint.revision
                or submission.report_pdf_sha256 != acceptance.pdf
                or submission.interrupt_id != f"amend-{acceptance.pdf}"
            ):
                raise SessionConflict("The amendment is not tied to the current accepted report.")
            if any(event.submission_id == submission.submission_id for event in checkpoint.revisions):
                raise SessionConflict("This submission has already been applied.")
            self._read_artifact(acceptance.pdf, "pdf")
            revised = revised_project(checkpoint, submission)
            revised.prior_acceptances.append(acceptance)
            revised.acceptance = None
            state = invalidate_derived({"session": revised.model_dump(mode="json")})
            self._invoke(graph, state, config, durability="sync")
            return self._view(graph, config)

    def recover(self, session_id: UUID | str) -> SessionView:
        session_id = UUID(str(session_id))
        with self._execution_lock(session_id), self._open_graph(session_id) as (graph, config):
            view = self._view(graph, config)
            if view.status == "diagnostic" and view.recovery_note:
                state = invalidate_derived({"session": view.checkpoint.model_dump(mode="json")})
                self._invoke(graph, state, config, durability="sync")
                return self._view(graph, config)
            if view.status not in {"running", "error"} or view.interrupt is not None:
                raise SessionConflict("There is no interrupted execution to recover.")
            self._invoke(graph, None, config, durability="sync")
            return self._view(graph, config)

    def _read_artifact(self, digest: str, extension: str) -> bytes:
        data = (self.runs.root / "forecast-artifacts" / f"{digest}.{extension}").read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError("The saved report no longer matches its recorded hash.")
        return data

    def artifact(self, session_id: UUID | str, revision: int, extension: str) -> bytes:
        report = next(
            (item for item in self.inspect(session_id).checkpoint.draft_reports if item.revision == revision),
            None,
        )
        if report is None:
            raise KeyError(revision)
        digest = {"pdf": report.pdf, "html": report.html, "json": report.json_sha256}[extension]
        if digest is None:
            raise ValueError(f"The {extension} artifact is unavailable for this revision.")
        return self._read_artifact(digest, extension)
