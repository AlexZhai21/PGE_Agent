import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import models
from .contracts.group1 import HistoricalContextV2
from .contracts.group2 import OPERATIONS, contract_schema
from .adapters import FixtureForecaster, FixtureRetriever, JsonForecaster, JsonRetriever
from .demo import scenario
from .intake import DocumentParser, FactExtractor, apply_fact, autofill_candidates
from .models import ProjectRecord
from .reporting import render_report
from .storage import RunStore
from .workflow import generate


def add_session_commands(commands):
    command = commands.add_parser("session", help="Start, reopen, or resume a durable forecast")
    steps = command.add_subparsers(dest="session_command", required=True)
    start = steps.add_parser("start")
    source = start.add_mutually_exclusive_group(required=True)
    source.add_argument("--aa", type=Path)
    source.add_argument("--project", type=Path)
    start.add_argument("--as-of", type=date.fromisoformat)
    steps.add_parser("inspect").add_argument("session_id")
    steps.add_parser("recover").add_argument("session_id")
    resume = steps.add_parser("resume")
    resume.add_argument("session_id")
    resume.add_argument("--submission", type=Path, required=True)
    amend = steps.add_parser("amend")
    amend.add_argument("session_id")
    amend.add_argument("--submission", type=Path, required=True)
    export = steps.add_parser("export")
    export.add_argument("session_id")
    export.add_argument("--revision", type=int, required=True)
    export.add_argument("--format", choices=["pdf", "html", "json"], required=True)


def session_command(args):
    from .orchestration.state import SessionProject
    from .orchestration.sessions import SessionStore
    from .orchestration.state import BlockerSubmission, ConfirmationSubmission, ReviewSubmission

    store = SessionStore()
    step = args.session_command
    if step == "start":
        as_of = args.as_of or date.today()
        if args.aa:
            view = store.start_aa(args.aa.read_bytes(), args.aa.name, as_of=as_of)
        else:
            project = SessionProject.model_validate_json(args.project.read_bytes())
            view = store.start(project, as_of=as_of)
    elif step == "inspect":
        view = store.inspect(args.session_id)
    elif step == "recover":
        view = store.recover(args.session_id)
    elif step == "amend":
        view = store.amend(args.session_id, ReviewSubmission.model_validate_json(args.submission.read_bytes()))
    elif step == "resume":
        interrupted = store.inspect(args.session_id).interrupt
        if interrupted is None:
            raise ValueError("The session has no active engineer form.")
        submission_type = {
            "initial_confirmation": ConfirmationSubmission,
            "engineering_blocker": BlockerSubmission,
            "draft_review": ReviewSubmission,
        }[interrupted.kind]
        submission = submission_type.model_validate_json(args.submission.read_bytes())
        view = store.resume(args.session_id, submission)
    else:
        sys.stdout.buffer.write(store.artifact(args.session_id, args.revision, args.format))
        return
    print(view.model_dump_json(indent=2))


def add_project_args(run):
    run.add_argument("--project", required=True)
    run.add_argument("--aa")
    run.add_argument("--autofill", action="store_true", help="Fill empty fields from unambiguous AA suggestions.")
    run.add_argument("--history")
    run.add_argument("--forecast")
    run.add_argument("--output")


def main():
    parser = argparse.ArgumentParser(description="Local Group 3 prototype")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo")
    demo.add_argument("--scenario", choices=["complete","missing","conflict"], default="complete")
    demo.add_argument("--output", default=".local/exports")
    run = sub.add_parser("run", help="Start a checkpointed forecast from a reviewed project")
    replay = sub.add_parser("replay", help="Replay legacy one-shot integration fixtures")
    for cmd in (run, replay):
        add_project_args(cmd)
    engineering = sub.add_parser("engineering", help="Exercise one segmented Group 2 operation")
    engineering.add_argument("operation", choices=OPERATIONS)
    engineering.add_argument("--request", required=True, help="Typed request JSON file")
    engineering.add_argument("--responses", help="Replay an operation-keyed response bundle")
    engineering.add_argument("--demo", nargs="?", const="clear", choices=["clear", "blocked", "missing_reservation"],
                             help="Enable demo data; without a response bundle use this synthetic scenario")
    sub.add_parser("schemas")
    add_session_commands(sub)
    args = parser.parse_args()
    if args.command == "session":
        try:
            session_command(args)
        except (ValueError, OSError, KeyError) as exc:
            parser.exit(1, f"{exc}\n")
        return
    if args.command == "schemas":
        output = Path("docs/schemas")
        output.mkdir(parents=True, exist_ok=True)
        for record in (models.ProjectRecord, models.EvidenceItem, models.InputIssue, models.HistoricalContext,
                       HistoricalContextV2, models.ForecastResult, models.AssessmentRun):
            (output / f"{record.__name__}.json").write_text(json.dumps(record.model_json_schema(), indent=2))
        (output / "Group2Operations.json").write_text(json.dumps(contract_schema(), indent=2))
        print(output)
        return
    if args.command == "engineering":
        from .providers.demo.group2 import DemoEngineeringProvider
        from .providers.group2 import ComponentError, EngineeringClient, JsonEngineeringProvider, installed_engineering
        try:
            if args.responses:
                provider = JsonEngineeringProvider(Path(args.responses).read_text(encoding="utf-8"))
                client = EngineeringClient(provider, allow_demo=bool(args.demo))
            elif args.demo:
                client = EngineeringClient(DemoEngineeringProvider(args.demo), allow_demo=True)
            else:
                client = installed_engineering()
            request = json.loads(Path(args.request).read_text(encoding="utf-8"))
            print(client.call(args.operation, request).model_dump_json(indent=2))
        except ComponentError as exc:
            parser.exit(1, f"{exc.kind}: {exc}\n")
        except (ValueError, OSError) as exc:
            parser.exit(1, f"{exc}\n")
        return
    store = RunStore()
    if args.command == "demo":
        sample = scenario(args.scenario)
        result = generate(sample.project, retriever=FixtureRetriever(sample),
                          forecaster=FixtureForecaster(sample), allow_demo=True)
    else:
        from .orchestration.state import SessionProject
        from .orchestration.sessions import SessionStore
        legacy = args.command == "replay" or bool(args.history or args.forecast or args.output)
        if legacy and args.command == "run":
            print("Using legacy fixture replay for explicit component/export flags. Use pge-agent replay for this mode.", file=sys.stderr)
        model = ProjectRecord if legacy else SessionProject
        project = model.model_validate_json(Path(args.project).read_bytes())
        documents, evidence = [], []
        if args.aa:
            data = Path(args.aa).read_bytes()
            document = DocumentParser().parse(data,Path(args.aa).name)
            store.save_document(data)
            documents.append(document)
            evidence = FactExtractor().extract(document)
            if args.autofill:
                for fact in autofill_candidates(project, evidence):
                    project, evidence = apply_fact(project, evidence, fact.evidence_id)
        if not legacy:
            from .demo import NORTH_VALLEY_DEMO_SHA
            hashes = tuple(d.sha256 for d in documents)
            view = SessionStore(store.root).start(project, as_of=date.today(), document_hashes=hashes,
                                                  evidence=tuple(evidence), demo=hashes == (NORTH_VALLEY_DEMO_SHA,))
            print(view.model_dump_json(indent=2))
            return
        result = generate(project, documents=documents, evidence=evidence,
            retriever=JsonRetriever(Path(args.history).read_text()) if args.history else None,
            forecaster=JsonForecaster(Path(args.forecast).read_text()) if args.forecast else None)
    store.save(result)
    output = Path(args.output or ".local/exports") / result.run_id
    output.mkdir(parents=True, exist_ok=True)
    (output / "report.html").write_text(render_report(result))
    (output / "assessment.json").write_text(result.model_dump_json(indent=2))
    print(f"Run: {result.run_id}\nHTML and JSON: {output}\nValidation errors: {len(result.validation_errors)}")
    if result.validation_errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
