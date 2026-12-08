"""Reproduce the North Valley engineer review using the public session API."""
import argparse
import json
import os
from datetime import date
from pathlib import Path
from uuid import uuid4

from pge_agent.orchestration.sessions import SessionStore
from pge_agent.orchestration.state import ConfirmationSubmission, ReviewSubmission
from pge_agent.validation import quantitative_values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, help="Use this local session store")
    args = parser.parse_args()
    os.environ["PGE_PLANNER_MODEL"] = ""  # Force offline planning for this example.
    store = SessionStore(args.data_dir)
    aa = Path(__file__).with_name("north-valley-synthetic-aa.pdf")
    view = store.start_aa(aa.read_bytes(), aa.name, as_of=date(2026, 12, 6))
    sid = view.checkpoint.session_id
    print(f"Session {sid} | {view.status}")
    print(f"{view.interrupt.affected_locations} affected locations / {view.interrupt.circuit_structures} circuit structures")
    assert (view.interrupt.affected_locations, view.interrupt.circuit_structures) == (42, 110)

    def guard(view):
        return dict(actor="Walkthrough engineer", submission_id=uuid4(),
                    interrupt_id=view.interrupt.interrupt_id, expected_revision=view.checkpoint.revision)

    view = store.resume(sid, ConfirmationSubmission(
        **guard(view), construction_start=view.interrupt.construction_start, affected_locations=42,
    ))
    assert view.status == "awaiting_review"
    first = store.artifact(sid, view.checkpoint.revision, "json")
    print(f"Draft {view.checkpoint.revision}: {view.checkpoint.results.hours.data.expected:g} provisional hours")
    assert view.checkpoint.results.hours.data.expected == 504
    view = store.resume(sid, ReviewSubmission(
        **guard(view), action="revise", confirm_interface=True,
        changes={"interface": "distribution", "complexity": "standard"},
        reason="Engineer confirmed transmission and distribution work and standard complexity.",
    ))
    assert view.checkpoint.results.hours.data.expected == 672
    assert first == store.artifact(sid, 2, "json")
    report = json.loads(store.artifact(sid, view.checkpoint.revision, "json"))["assessment"]
    assert not report["validation_errors"], report["validation_errors"]
    assert quantitative_values(report["forecast"]).keys() <= report["forecast"]["numeric_refs"].keys()
    assert store.inspect(sid).status == "awaiting_review"
    print(f"Draft {view.checkpoint.revision}: {report['forecast']['hours']['total']:g} revised hours")
    print(f"Report integrity errors: {len(report['validation_errors'])} | Acceptance allowed: {view.interrupt.acceptance_allowed}")
    for draft in view.checkpoint.draft_reports:
        for ext, digest in (("pdf", draft.pdf), ("html", draft.html), ("json", draft.json_sha256)):
            if digest:
                path = store.runs.root / "forecast-artifacts" / (digest + "." + ext)
                print(f"Revision {draft.revision} {ext}: {path}")
    print(f"Inspect this session in the same data directory with: pge-agent session inspect {sid}")


if __name__ == "__main__":
    main()
