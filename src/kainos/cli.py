"""Kainos CLI (P0.07) — inspect the CODEX and Semantic IR from the shell.

The concrete form of inspectability (invariant #9): humans (and later
experiments) can read the CODEX and validate IRs without writing code.

Usage:
    kainos codex add    --file assertion.json [--db data/codex.sqlite]
    kainos codex query  [--subject S] [--relation R] [--status STATUS] [--db P]
    kainos codex explain <id> [--db P]
    kainos codex dump   [--out out.json] [--db P]
    kainos ir validate  <file.json>

Exit codes: 0 on success (``ir validate`` prints ``OK``); 1 on a handled
error (bad file/JSON/schema — message on stderr); 2 on usage error (argparse).
``codex query`` prints one JSON object per line (JSON lines, sorted keys);
``codex explain`` of an unknown id prints the ``{"id": ..., "missing": true}``
rendering with exit 0 — explain never raises (plan 10.1).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from pathlib import Path

from kainos.agenda import (
    AgendaStore,
    KanboardClient,
    OpClient,
    ingest_github,
    ingest_local,
    migrate_op,
    pull,
    push,
)
from kainos.agenda.dayplan import plan_day
from kainos.agenda.identities import check_scope, load_personas
from kainos.agenda.workflow import (
    InvalidTransition,
    approve,
    decompose,
    emergency_help,
    goal_close,
    hold_meeting,
    milestone_approve,
    milestone_meeting,
    propose,
    start_task,
    task_report,
)
from kainos.codex.explain import explain
from kainos.codex.models import Assertion, EpistemicState
from kainos.codex.sqlite import SqliteCodexStore
from kainos.codex.store import CodexStore
from kainos.corpus import export_corpus, verify_corpus
from kainos.harness.report import render
from kainos.harness.runner import (
    Result,
    load_results,
    render_listing,
    run_experiments,
    selected,
)
from kainos.ir.codec import validate
from kainos.regex.ir import to_ir
from kainos.regex.pipeline import default_codex, describe

__all__ = ["DEFAULT_DB", "main"]

DEFAULT_DB = "data/codex.sqlite"


class CliError(Exception):
    """A handled CLI error (bad file / JSON / schema) — message goes to stderr, exit 1."""


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point (``[project.scripts] kainos``). Returns the exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.domain == "corpus":
            return _corpus(args)
        if args.domain == "agenda":
            return _agenda(args)
        if args.domain == "cases":
            return _cases(args)
        if args.domain == "strategy":
            return _strategy(args)
        if args.domain == "ir":
            return _ir_validate(args.file)
        if args.domain == "experiment":
            if args.command == "list":
                return _experiment_list()
            if args.command == "run":
                return _experiment_run(args)
            if args.command == "report":
                return _experiment_report(args)
            raise CliError(f"unhandled experiment command: {args.command!r}")
        if args.domain == "regex":
            if args.command == "describe":
                return _regex_describe(args)
            if args.command == "explain":
                return _regex_explain(args)
            raise CliError(f"unhandled regex command: {args.command!r}")
        if args.domain == "tutor":
            if args.command == "serve":
                return _tutor_serve(args)
            raise CliError(f"unhandled tutor command: {args.command!r}")
        if args.domain == "modela":
            if args.command == "train":
                return _modela_train(args)
            if args.command == "predict":
                return _modela_predict(args)
            raise CliError(f"unhandled modela command: {args.command!r}")
        if args.domain == "q20":
            if args.command == "growth":
                return _q20_growth(args)
            raise CliError(f"unhandled q20 command: {args.command!r}")
        store = _open_store(args.db)
        try:
            if args.command == "add":
                return _codex_add(store, args.file)
            if args.command == "query":
                return _codex_query(store, args)
            if args.command == "explain":
                return _codex_explain(store, args.id)
            if args.command == "dump":
                return _codex_dump(store, args.out)
            raise CliError(f"unhandled codex command: {args.command!r}")
        finally:
            store.close()
    except CliError as e:
        print(str(e), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


def _agenda(args) -> int:
    """``kainos agenda ingest|projects|events|mirror|migrate|serve`` (02 spec)."""
    import os

    if args.command == "serve":
        # The service opens its own store (and a tick thread); hand off
        # before the shared store below is opened.
        from kainos.agenda.serve import main as _serve_main

        argv = ["--db", args.db, "--port", str(args.port), "--kanboard", args.kanboard or ""]
        token = args.kanboard_token or os.environ.get("KANBOARD_API_TOKEN", "")
        if token:
            argv += ["--kanboard-token", token]
        return _serve_main(argv)

    store = AgendaStore(args.db)
    try:
        if args.command == "ingest":
            counts = ingest_local(store, Path(args.root))
            print(f"ingest local[{args.root}]: {counts}")
            if args.github:
                inc = tuple(s.strip() for s in args.github_include.split(",")) if args.github_include else None
                exc = tuple(s.strip() for s in args.github_exclude.split(",")) if args.github_exclude else ()
                gcounts = ingest_github(store, args.github, include=inc, exclude=exc)
                print(f"ingest github[{args.github}]: {gcounts}")
            return 0
        if args.command == "projects":
            for p in store.list_projects(include_stale=args.stale):
                flag = " [stale]" if (args.stale and p.id in _stale_of(store)) else ""
                extra = f" head={p.head[:8]}" if p.head else ""
                extra += f" remote={p.remote}" if p.remote else ""
                print(f"{p.id}\t{p.kind}\t{p.name}{extra}{flag}")
            return 0
        if args.command == "events":
            for e in store.events(project_id=args.project, name=args.name, limit=args.limit):
                detail = json.dumps(e.detail, sort_keys=True)
                print(f"{e.id}\t{e.name}\t{e.project_id}\t{detail}")
            return 0
        if args.command == "context":
            from kainos.agenda.context import markdown_context, render_context
            ctx = render_context(store, args.db, args.project, events_limit=args.events)
            if args.markdown:
                print(markdown_context(ctx))
            else:
                print(json.dumps(ctx, indent=2, sort_keys=True, default=str))
            return 0
        if args.command == "codex":
            if args.codex_command != "add":
                raise CliError("unknown codex command (only 'add' today)")
            from kainos.agenda.context import CodexError, codex_add, make_assertion
            if getattr(args, "file", None):
                try:
                    a_dict = json.loads(Path(args.file).read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as e:
                    raise CliError(f"cannot read assertion file: {e}") from None
            else:
                for req, flag in (("aid", "--id"), ("subject", "--subject"),
                                  ("relation", "--relation"), ("aobject", "--object"),
                                  ("observer", "--observer")):
                    if not getattr(args, req):
                        raise CliError(f"codex add needs {flag} (or --file with full JSON)")
                a_dict = make_assertion(args.aid, args.subject, args.relation, args.aobject,
                                        args.observer, status=args.status, source_uri=args.asource)
            try:
                aid = codex_add(store, args.db, args.project, a_dict)
            except (CodexError, KeyError, TypeError, ValueError) as e:
                raise CliError(f"invalid assertion (kainos/codex/1): {e}") from None
            print(f"codified {aid} on {args.project}")
            return 0
        if args.command == "mirror":
            token = args.token or os.environ.get("KANBOARD_API_TOKEN", "")
            if not token:
                raise CliError("no Kanboard token (--token or KANBOARD_API_TOKEN)")
            client = KanboardClient(args.kanboard, token)
            report = push(store, client) if args.mirror_command == "push" else pull(store, client)
            print(f"mirror {args.mirror_command}: {report}")
            return 0
        if args.command == "migrate":
            token = args.token or os.environ.get("OP_API_TOKEN", "")
            if not token:
                raise CliError("no OpenProject token (--token or OP_API_TOKEN)")
            report = migrate_op(store, OpClient(args.op, token))
            print(f"migrate op: {report}")
            return 0
        if args.command == "workflow":
            cmd = args.wf_command
            try:
                if cmd == "propose":
                    proj = _must_project(store, args.project)
                    wf = propose(store, proj, args.title, args.proposer)
                    print(f"workflow {wf}: proposed ({args.proposer})")
                elif cmd == "meeting":
                    parts = [p.strip() for p in args.participants.split(",") if p.strip()]
                    hold_meeting(store, args.workflow, parts, args.notes)
                    print(f"workflow {args.workflow}: meeting held ({len(parts)} participants)")
                elif cmd == "approve":
                    approve(store, args.workflow, args.approver)
                    print(f"workflow {args.workflow}: approved by {args.approver}")
                elif cmd == "decompose":
                    milestones = _parse_milestones(args.milestones)
                    decompose(store, args.workflow, milestones)
                    print(f"workflow {args.workflow}: decomposed ({sum(len(v) for v in milestones.values())} tasks)")
                elif cmd == "start":
                    start_task(store, args.workflow, args.task)
                    print(f"workflow {args.workflow}: {args.task} started")
                elif cmd == "report":
                    task_report(store, args.workflow, args.task, args.ok, args.detail)
                    print(f"workflow {args.workflow}: {args.task} reported ok={args.ok}")
                elif cmd == "milestone-meeting":
                    parts = [p.strip() for p in args.participants.split(",") if p.strip()]
                    milestone_meeting(store, args.workflow, args.milestone, parts)
                    print(f"workflow {args.workflow}: milestone meeting ({args.milestone})")
                elif cmd == "milestone-approve":
                    milestone_approve(store, args.workflow, args.milestone, args.approver)
                    print(f"workflow {args.workflow}: milestone {args.milestone} approved by {args.approver}")
                elif cmd == "close":
                    goal_close(store, args.workflow, args.approver, args.narrative)
                    print(f"workflow {args.workflow}: goal closed by {args.approver}")
                elif cmd == "help":
                    emergency_help(store, args.workflow, args.identity, args.reason)
                    print(f"workflow {args.workflow}: emergency help requested by {args.identity}")
            except InvalidTransition as e:
                print(f"refused: {e}", file=sys.stderr)
                return 1
            return 0
        if args.command == "day":
            proj = _must_project(store, args.project)
            end = float(args.end) if args.end else time.time() + 8 * 3600
            plan = plan_day(store, proj.id, time.time(), end, window_s=args.window)
            print(plan.render())
            print(f"fingerprint: {plan.fingerprint()}")
            return 0
        if args.command == "deadline":
            if args.deadline_command == "add":
                proj = _must_project(store, args.project)
                did = store.deadline_add(proj.id, args.label, args.due, args.effort)
                store.add_event(
                    "deadline_added",
                    proj.id,
                    {"deadline": did, "label": args.label, "due": args.due, "effort": args.effort},
                )
                print(f"deadline {did}: {args.label} (due {args.due:.0f}, effort {args.effort}s)")
            elif args.deadline_command == "list":
                for d in store.deadlines(project_id=args.project):
                    print(f"{d['id']}\t{d['project_id']}\t{d['label']}\t{d['due']:.0f}\t{d['effort_s']}\t{d['status']}")
            elif args.deadline_command == "ingest-cases":
                proj = _must_project(store, args.project)
                from kainos.agenda.cases_bridge import sync_cases_deadlines
                rep = sync_cases_deadlines(store, args.cases_db, proj.id, args.as_of)
                store.add_event(
                    "cases_deadlines_synced",
                    proj.id,
                    {"copied": len(rep["copied"]), "unchanged": len(rep["unchanged"]),
                     "closed": len(rep["closed"])},
                )
                import json as _json
                print(_json.dumps(rep, indent=1, sort_keys=True, default=str))
            else:
                return 2
            return 0
        if args.command == "identity":
            if args.identity_command == "list":
                personas = load_personas()
                for name in sorted(personas):
                    persona = personas[name]
                    print(f"{name}\t{persona.role}\t{persona.theme}")
                return 0
            if args.identity_command == "check":
                proj = _must_project(store, args.project)
                result = check_scope(proj, args.persona, args.role, path=args.path, command=args.check_command)
                print(("ALLOW " if result.allowed else "DENY  ") + result.reason)
                return 0 if result.allowed else 1
            return 2
        return 2
    finally:
        store.close()


def _cases(args) -> int:
    """``kainos cases open|evidence|answer|deadlines|decision|question|deadline|report|matters`` (ADR-0033)."""
    from kainos.cases import CasesModule
    from kainos.module.base import CapabilityGap
    from kainos.module.space import Space

    space = Space()
    m = CasesModule(db=args.db)
    space.install(m)
    board = space._seats["cases"].board

    def call(cap: str, payload: dict) -> dict:
        try:
            return m.provide(cap, payload, board)[-1].context.data
        except CapabilityGap as e:
            raise CliError(str(e))

    cmd = args.command
    if cmd == "open":
        data = call("open_matter", {
            "title": args.title, "jurisdiction": args.jurisdiction,
            "owner": args.owner, "question": args.question,
            "as_of": args.as_of})
    elif cmd == "evidence":
        data = call("add_evidence", {
            "matter": args.matter, "kind": args.kind,
            "source": args.source, "quote": args.quote,
            "note": args.note, "as_of": args.as_of})
    elif cmd == "answer":
        try:
            facts = json.loads(args.facts)
        except json.JSONDecodeError as e:
            raise CliError(f"bad --facts JSON: {e}")
        data = call("answer", {
            "matter": args.matter, "facts": facts, "as_of": args.as_of})
    elif cmd == "deadlines":
        payload = {"matter": args.matter, "as_of": args.as_of}
        if args.facts:
            try:
                payload["facts"] = json.loads(args.facts)
            except json.JSONDecodeError as e:
                raise CliError(f"bad --facts JSON: {e}")
        data = call("deadlines", payload)
    elif cmd == "decision":
        data = call("decision", {
            "matter": args.matter, "choice": args.choice,
            "rationale": args.rationale, "as_of": args.as_of})
    elif cmd == "question":
        data = call("open_question", {
            "matter": args.matter, "question": args.question,
            "owner": args.owner, "due": args.due,
            "as_of": args.as_of})
    elif cmd == "deadline":
        # a hand-recorded deadline fact (no codex consult)
        m._store_handle().add_deadline(
            args.matter, args.label, args.due, args.basis, args.as_of)
        data = call("deadlines", {
            "matter": args.matter, "as_of": args.as_of})
    elif cmd == "report":
        data = call("matter_report", {"matter": args.matter})
    elif cmd == "matters":
        data = call("matters", {})
    else:  # pragma: no cover
        raise CliError(f"unhandled cases command: {cmd!r}")
    print(json.dumps(data, indent=1, sort_keys=True, default=str))
    return 0


def _strategy(args) -> int:
    """``kainos strategy add|propose|outcome|promote|card|list`` (ADR-0034)."""
    from kainos.module.base import CapabilityGap
    from kainos.module.space import Space

    from .strategy import StrategyModule

    space = Space()
    m = StrategyModule(db=args.db)
    space.install(m)
    board = space._seats["strategy"].board

    def call(cap: str, payload: dict) -> dict:
        try:
            return m.provide(cap, payload, board)[-1].context.data
        except CapabilityGap as e:
            raise CliError(str(e))

    cmd = args.command
    if cmd == "add":
        data = call("add_strategy", {
            "situation_class": args.situation, "move": args.move,
            "principle_tags": json.loads(args.tags) if args.tags else [],
            "doctrine_refs": json.loads(args.refs) if args.refs else [],
            "target_tribunal": args.tribunal,
            "id": args.id, "as_of": args.as_of})
    elif cmd == "propose":
        data = call("propose_strategy", {
            "situation_class": args.situation, "move": args.move,
            "principle_tags": json.loads(args.tags) if args.tags else [],
            "doctrine_refs": json.loads(args.refs) if args.refs else [],
            "target_tribunal": args.tribunal,
            "proposer": args.proposer,
            "id": args.id, "as_of": args.as_of})
    elif cmd == "outcome":
        data = call("record_outcome", {
            "strategy": args.strategy,
            "used_when": args.used_when, "against": args.against,
            "result": args.result, "note": args.note,
            "as_of": args.as_of})
    elif cmd == "promote":
        data = call("promote_strategy", {
            "strategy": args.strategy, "as_of": args.as_of})
    elif cmd == "card":
        data = call("strategy_card", {"strategy": args.strategy})
    elif cmd == "list":
        data = call("strategies", {})
    else:  # pragma: no cover
        raise CliError(f"unhandled strategy command: {cmd!r}")
    print(json.dumps(data, indent=1, sort_keys=True, default=str))
    return 0


def _stale_of(store: AgendaStore) -> set[str]:
    known = set(store.stale_ids())
    return {p.id for p in store.list_projects(include_stale=True)} - known


def _must_project(store: AgendaStore, project_id: str):
    proj = store.get_project(project_id)
    if proj is None:
        raise CliError(f"unknown project {project_id!r} (run `agenda ingest` first)")
    return proj


def _parse_milestones(spec: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for part in spec.split("|"):
        if not part.strip():
            continue
        m, _, ts = part.partition(":")
        out[m.strip()] = [t.strip() for t in ts.split(";") if t.strip()]
    return out


def _corpus(args) -> int:
    """``kainos corpus export|verify`` — the white-matter corpus (04-W0)."""
    repo = Path(args.repo)
    if args.command == "export":
        counts = export_corpus(
            repo,
            Path(args.out),
            devcodex=args.devcodex,
            devcodex_data=args.devcodex_data,
        )
        detail = ", ".join(f"{k} {v}" for k, v in sorted(counts.items()) if k != "total")
        print(f"corpus: {counts['total']} tuples ({detail}) -> {args.out}")
        return 0
    report = verify_corpus(
        repo,
        Path(args.file),
        devcodex=args.devcodex,
        devcodex_data=args.devcodex_data,
    )
    print(
        f"corpus verify: kept {report['kept']}, dropped {report['dropped']} "
        f"(total {report['total']})"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kainos",
        description="Kainos-Logos CLI — inspect the CODEX and Semantic IR (invariant #9).",
    )
    domains = p.add_subparsers(dest="domain", required=True)

    codex = domains.add_parser("codex", help="CODEX assertion store operations")
    csub = codex.add_subparsers(dest="command", required=True)

    pa = csub.add_parser("add", help="add an assertion from a JSON file (kainos/codex/1 dict)")
    pa.add_argument("--file", required=True, help="path to the assertion JSON file")
    pa.add_argument("--db", default=DEFAULT_DB, help=f"sqlite path (default: {DEFAULT_DB})")

    pq = csub.add_parser("query", help="query assertions; one JSON object per line on stdout")
    pq.add_argument("--subject", help="filter by subject term id")
    pq.add_argument("--relation", help="filter by relation term id")
    pq.add_argument("--status", help="filter by epistemic status (candidate|established|...)")
    pq.add_argument("--db", default=DEFAULT_DB)

    pe = csub.add_parser("explain", help="print the assertion's recursive evidence chain")
    pe.add_argument("id", help="assertion id")
    pe.add_argument("--db", default=DEFAULT_DB)

    pd = csub.add_parser("dump", help="dump the store as {terms, assertions} JSON")
    pd.add_argument("--out", help="write to this file instead of stdout")
    pd.add_argument("--db", default=DEFAULT_DB)

    ag = domains.add_parser("agenda", help="built-in PM of record (world tree, Kanboard mirror, OP migration)")
    a = ag.add_subparsers(dest="command", required=True)
    ai = a.add_parser("ingest", help="scan ~/Projects (+ GitHub) into the world tree; idempotent")
    ai.add_argument("--root", default=str(Path.home() / "Projects"), help="projects root (default: ~/Projects)")
    ai.add_argument("--github", default=None, help="also scan this GitHub account (public API)")
    ai.add_argument("--github-include", default=None, help="comma list: only these repos (also forces included forks)")
    ai.add_argument("--github-exclude", default=None, help="comma list: never these repos")
    ai.add_argument("--db", default="data/agenda.sqlite")
    ap = a.add_parser("projects", help="list world-tree projects")
    ap.add_argument("--stale", action="store_true", help="include stale projects")
    ap.add_argument("--db", default="data/agenda.sqlite")
    ae = a.add_parser("events", help="query the ledger")
    ae.add_argument("--project", default=None)
    ae.add_argument("--name", default=None)
    ae.add_argument("--limit", type=int, default=50)
    ae.add_argument("--db", default="data/agenda.sqlite")
    ac = a.add_parser("context", help="the rehydration document for one project (the backbone)")
    ac.add_argument("project")
    ac.add_argument("--markdown", action="store_true", help="render the document projection")
    ac.add_argument("--events", type=int, default=50, help="recent ledger rows to include")
    ac.add_argument("--db", default="data/agenda.sqlite")
    ax = a.add_parser("codex", help="codify facts into a project's context instance")
    ax.add_argument("project", help="project id ('world' = the inherited style codex)")
    xsub = ax.add_subparsers(dest="codex_command", required=True)
    xa = xsub.add_parser("add", help="one assertion (flags, or --file with full kainos/codex/1 JSON)")
    xa.add_argument("--file", help="assertion JSON file (wins over flags)")
    xa.add_argument("--id", dest="aid", help="stable assertion id")
    xa.add_argument("--subject")
    xa.add_argument("--relation")
    xa.add_argument("--object", dest="aobject")
    xa.add_argument("--status", default="established",
                    help="candidate|established|disputed|obsolete|hypothesis|ambiguous|contradicted|inapplicable")
    xa.add_argument("--observer", help="who observed this (provenance is mandatory)")
    xa.add_argument("--source", dest="asource", help="provenance source uri (file, URL, conversation ref)")
    xa.add_argument("--db", default="data/agenda.sqlite")
    am = a.add_parser("mirror", help="sync the Kanboard mirror")
    ms = am.add_subparsers(dest="mirror_command", required=True)
    for cmd, helpt in (("push", "module -> Kanboard (idempotent deltas)"), ("pull", "Kanboard -> module (human edits)")):
        pm = ms.add_parser(cmd, help=helpt)
        pm.add_argument("--kanboard", default="http://localhost:8085")
        pm.add_argument("--token", default=None, help="Kanboard app API token (or env KANBOARD_API_TOKEN)")
        pm.add_argument("--db", default="data/agenda.sqlite")
    amig = a.add_parser("migrate", help="one-time migration from a source")
    migs = amig.add_subparsers(dest="migrate_source", required=True)
    pop = migs.add_parser("op", help="import OpenProject (migration source only, then retired)")
    pop.add_argument("--op", default="http://localhost:8080", help="OpenProject base URL")
    pop.add_argument("--token", default=None, help="OpenProject API token (or env OP_API_TOKEN)")
    pop.add_argument("--db", default="data/agenda.sqlite")

    aw = a.add_parser("workflow", help="the Project Attack Pattern (propose/meeting/approve/decompose/...)")
    ws = aw.add_subparsers(dest="wf_command", required=True)
    pw = ws.add_parser("propose")
    pw.add_argument("--project", required=True)
    pw.add_argument("--title", required=True)
    pw.add_argument("--proposer", default="bogey")
    pw.add_argument("--db", default="data/agenda.sqlite")
    pm = ws.add_parser("meeting")
    pm.add_argument("--workflow", type=int, required=True)
    pm.add_argument("--participants", required=True, help="comma-separated identity names")
    pm.add_argument("--notes", default="")
    pm.add_argument("--db", default="data/agenda.sqlite")
    pa = ws.add_parser("approve")
    pa.add_argument("--workflow", type=int, required=True)
    pa.add_argument("--approver", required=True, help="the owner seat (Ziv) or an autonomy rule")
    pa.add_argument("--db", default="data/agenda.sqlite")
    pd = ws.add_parser("decompose")
    pd.add_argument("--workflow", type=int, required=True)
    pd.add_argument("--milestones", required=True, help="M1:t1;t2|M2:t1 (tasks semicolon-separated)")
    pd.add_argument("--db", default="data/agenda.sqlite")
    ps = ws.add_parser("start")
    ps.add_argument("--workflow", type=int, required=True)
    ps.add_argument("--task", required=True, help="task reference")
    ps.add_argument("--db", default="data/agenda.sqlite")
    pr = ws.add_parser("report")
    pr.add_argument("--workflow", type=int, required=True)
    pr.add_argument("--task", required=True)
    pr.add_argument("--ok", action="store_true")
    pr.add_argument("--detail", default="")
    pr.add_argument("--db", default="data/agenda.sqlite")
    pmm = ws.add_parser("milestone-meeting")
    pmm.add_argument("--workflow", type=int, required=True)
    pmm.add_argument("--milestone", required=True)
    pmm.add_argument("--participants", required=True)
    pmm.add_argument("--db", default="data/agenda.sqlite")
    pma = ws.add_parser("milestone-approve")
    pma.add_argument("--workflow", type=int, required=True)
    pma.add_argument("--milestone", required=True)
    pma.add_argument("--approver", required=True)
    pma.add_argument("--db", default="data/agenda.sqlite")
    pc = ws.add_parser("close")
    pc.add_argument("--workflow", type=int, required=True)
    pc.add_argument("--approver", required=True)
    pc.add_argument("--narrative", required=True)
    pc.add_argument("--db", default="data/agenda.sqlite")
    ph = ws.add_parser("help")
    ph.add_argument("--workflow", type=int, required=True)
    ph.add_argument("--identity", required=True)
    ph.add_argument("--reason", required=True)
    ph.add_argument("--db", default="data/agenda.sqlite")

    aid = a.add_parser("identity", help="identity roster + scope dry-run")
    ids = aid.add_subparsers(dest="identity_command", required=True)
    ip = ids.add_parser("list", help="list the persona roster")
    ip.add_argument("--db", default="data/agenda.sqlite")
    ic = ids.add_parser("check", help="scope dry-run: may this identity touch this path/command here?")
    ic.add_argument("--project", required=True)
    ic.add_argument("--persona", required=True)
    ic.add_argument("--role", required=True)
    ic.add_argument("--path", default=None)
    ic.add_argument("--command", default=None, dest="check_command", help="the command to test (dest renamed: --command would clobber the subcommand)")
    ic.add_argument("--db", default="data/agenda.sqlite")

    psv = a.add_parser("serve", help="the agenda service: JSON API + PWA shell + alert tick loop")
    psv.add_argument("--port", type=int, default=int(os.environ.get("AGENDA_PORT", "8095")))
    psv.add_argument("--kanboard", default="", help="mirror open HITL cards here (blank = off)")
    psv.add_argument("--kanboard-token", default=None, help="or env KANBOARD_API_TOKEN")
    psv.add_argument("--db", default="data/agenda.sqlite")

    pday = a.add_parser("day", help="day planner: deterministic schedule over the world's open work")
    day_s = pday.add_subparsers(dest="day_command", required=True)
    pdp = day_s.add_parser("plan", help="plan the day (deadline facts first, then open tasks; overflow = carryover)")
    pdp.add_argument("--project", required=True)
    pdp.add_argument("--end", default=None, help="day end: epoch seconds (default: now + 8h)")
    pdp.add_argument("--window", type=int, default=25 * 60, help="window seconds (default: 1500)")
    pdp.add_argument("--db", default="data/agenda.sqlite")

    pdd = a.add_parser("deadline", help="deadline facts (feed the risk cards + the day plan)")
    dd_s = pdd.add_subparsers(dest="deadline_command", required=True)
    pda = dd_s.add_parser("add", help="record a deadline fact")
    pda.add_argument("--project", required=True)
    pda.add_argument("--label", required=True)
    pda.add_argument("--due", type=float, required=True, help="epoch seconds")
    pda.add_argument("--effort", type=int, default=3600, help="estimated effort seconds (default 3600)")
    pda.add_argument("--db", default="data/agenda.sqlite")
    pdl = dd_s.add_parser("list", help="list deadline facts")
    pdl.add_argument("--project", default=None)
    pdl.add_argument("--db", default="data/agenda.sqlite")
    pci = dd_s.add_parser("ingest-cases", help="the M3.4 seam: copy matter deadline facts from a cases store (idempotent)")
    pci.add_argument("--project", required=True)
    pci.add_argument("--cases-db", required=True, help="path to the cases sqlite ledger")
    pci.add_argument("--as-of", required=True, help="ISO date (the recorded creation date; no wall clock)")
    pci.add_argument("--db", default="data/agenda.sqlite")

    cs = domains.add_parser("cases", help="case matters: tiered evidence, codex answers, owner decisions (ADR-0033)")
    c = cs.add_subparsers(dest="command", required=True)
    copen = c.add_parser("open", help="open (or return) a matter")
    copen.add_argument("--title", required=True)
    copen.add_argument("--jurisdiction", required=True)
    copen.add_argument("--owner", required=True)
    copen.add_argument("--question", required=True)
    copen.add_argument("--as-of", required=True, help="ISO date (the module keeps no wall clock)")
    copen.add_argument("--db", default="data/cases.sqlite")
    cev = c.add_parser("evidence", help="log evidence (kind determines tier: statute-span=T1, web-source=T2, model-note=T3)")
    cev.add_argument("--matter", required=True)
    cev.add_argument("--kind", required=True, choices=["statute-span", "web-source", "model-note"])
    cev.add_argument("--source", required=True)
    cev.add_argument("--quote", default=None)
    cev.add_argument("--note", default=None)
    cev.add_argument("--as-of", required=True)
    cev.add_argument("--db", default="data/cases.sqlite")
    cans = c.add_parser("answer", help="run the codex over the matter's facts (thin over leddom.reason.consult)")
    cans.add_argument("--matter", required=True)
    cans.add_argument("--facts", required=True, help="JSON list of {predicate, args}")
    cans.add_argument("--as-of", required=True)
    cans.add_argument("--db", default="data/cases.sqlite")
    cdl = c.add_parser("deadlines", help="matter deadline rows + codex SOL oracles (idempotent)")
    cdl.add_argument("--matter", required=True)
    cdl.add_argument("--facts", default=None, help="JSON facts for the SOL oracles")
    cdl.add_argument("--as-of", required=True)
    cdl.add_argument("--db", default="data/cases.sqlite")
    cdec = c.add_parser("decision", help="the owner's call, ledgered (the HITL point)")
    cdec.add_argument("--matter", required=True)
    cdec.add_argument("--choice", required=True)
    cdec.add_argument("--rationale", default=None)
    cdec.add_argument("--as-of", required=True)
    cdec.add_argument("--db", default="data/cases.sqlite")
    cq = c.add_parser("question", help="an open question with an owner + due state")
    cq.add_argument("--matter", required=True)
    cq.add_argument("--question", required=True)
    cq.add_argument("--owner", required=True)
    cq.add_argument("--due", default=None)
    cq.add_argument("--as-of", required=True)
    cq.add_argument("--db", default="data/cases.sqlite")
    cadd = c.add_parser("deadline", help="record a deadline fact on a matter")
    cadd.add_argument("--matter", required=True)
    cadd.add_argument("--label", required=True)
    cadd.add_argument("--due", required=True, help="ISO date")
    cadd.add_argument("--basis", default=None)
    cadd.add_argument("--as-of", required=True)
    cadd.add_argument("--db", default="data/cases.sqlite")
    crep = c.add_parser("report", help="full matter state + tier_check verdict")
    crep.add_argument("--matter", required=True)
    crep.add_argument("--db", default="data/cases.sqlite")
    cml = c.add_parser("matters", help="list the ledger's matters")
    cml.add_argument("--db", default="data/cases.sqlite")

    st = domains.add_parser("strategy", help="the argument-strategy board: cards, outcomes, promotion (ADR-0034)")
    s = st.add_subparsers(dest="command", required=True)
    sdb = "data/strategy.sqlite"
    sadd = s.add_parser("add", help="declare an owner strategy card (hypothesis)")
    sadd.add_argument("--situation", required=True, help="the situation class, in the owner's words")
    sadd.add_argument("--move", required=True, help="the argument move")
    sadd.add_argument("--tags", default=None, help="JSON list of principle tags")
    sadd.add_argument("--refs", default=None, help="JSON list of codex citation refs (doctrine the move leans on)")
    sadd.add_argument("--tribunal", default="any", help="the target tribunal (default: any)")
    sadd.add_argument("--id", default=None, help="explicit strategy id (default: slug of situation|move)")
    sadd.add_argument("--as-of", required=True, help="ISO date (the module keeps no wall clock)")
    sadd.add_argument("--db", default=sdb)
    spro = s.add_parser("propose", help="the untrusted lane: the bridge LLM proposes (never adds or promotes)")
    spro.add_argument("--situation", required=True)
    spro.add_argument("--move", required=True)
    spro.add_argument("--tags", default=None)
    spro.add_argument("--refs", default=None)
    spro.add_argument("--tribunal", default="any")
    spro.add_argument("--id", default=None)
    spro.add_argument("--proposer", required=True, help="whoever proposed (the lane is provenanced)")
    spro.add_argument("--as-of", required=True)
    spro.add_argument("--db", default=sdb)
    sout = s.add_parser("outcome", help="record an outcome (the promotion evidence)")
    sout.add_argument("--strategy", required=True)
    sout.add_argument("--used-when", required=True, help="ISO date the move was used")
    sout.add_argument("--against", required=True, help="who it was used against")
    sout.add_argument("--result", required=True, choices=["win", "loss", "backfire", "inconclusive"])
    sout.add_argument("--note", default=None)
    sout.add_argument("--as-of", required=True)
    sout.add_argument("--db", default=sdb)
    sprom = s.add_parser("promote", help="the owner's call: refused without a logged win")
    sprom.add_argument("--strategy", required=True)
    sprom.add_argument("--as-of", required=True)
    sprom.add_argument("--db", default=sdb)
    scard = s.add_parser("card", help="the full card (outcomes + the doctrine/strategy separation)")
    scard.add_argument("--strategy", required=True)
    scard.add_argument("--db", default=sdb)
    slist = s.add_parser("list", help="the board's cards")
    slist.add_argument("--db", default=sdb)

    cp = domains.add_parser("corpus", help="white-matter corpus export (04-W0)")
    csub = cp.add_subparsers(dest="command", required=True)
    ce = csub.add_parser("export", help="harvest re-checkable tuples -> JSONL (deterministic)")
    ce.add_argument("--repo", default=".", help="repo root (default: cwd)")
    ce.add_argument("--out", default="corpus.jsonl", help="output file (default: corpus.jsonl)")
    ce.add_argument("--devcodex", default=None, help="path to the devcodex CLI (default: auto-detect)")
    ce.add_argument("--devcodex-data", default=None, help="devcodex data dir with packs/ (default: beside the binary)")
    cv = csub.add_parser("verify", help="re-derive and compare a stored corpus (drop-rate reported)")
    cv.add_argument("file", help="stored corpus JSONL")
    cv.add_argument("--repo", default=".", help="repo root (default: cwd)")
    cv.add_argument("--devcodex", default=None)
    cv.add_argument("--devcodex-data", default=None)

    ir = domains.add_parser("ir", help="Semantic IR operations")
    isub = ir.add_subparsers(dest="command", required=True)
    pv = isub.add_parser("validate", help="validate an IR JSON file against kainos/ir/1")
    pv.add_argument("file", help="path to the IR JSON file")

    ex = domains.add_parser("experiment", help="experiment harness (measure, don't argue)")
    esub = ex.add_subparsers(dest="command", required=True)
    esub.add_parser("list", help="registered experiments + thresholds")
    er = esub.add_parser("run", help="run experiments; persists results/<name>.{json,md}")
    group = er.add_mutually_exclusive_group(required=True)
    group.add_argument("--all", action="store_true", help="run every registered experiment")
    group.add_argument("--name", help="run one experiment (exact key or unique short name)")
    group.add_argument("--phase", type=int, help="run all experiments registered for phase N")
    er.add_argument("--results-dir", default="results", help="output dir (default: results)")
    ep = esub.add_parser("report", help="render a markdown report from persisted results")
    ep.add_argument("--out", help="write the report to this file (default: stdout)")
    ep.add_argument("--phase", type=int, default=None, help="only results of phase N (eN.* registry keys)")
    ep.add_argument("--results-dir", default="results", help="results dir to read (default: results)")

    rx = domains.add_parser("regex", help="Phase 1 NL-regex pipeline (parse - resolve - emit - judge)")
    rsub = rx.add_subparsers(dest="command", required=True)
    rd = rsub.add_parser("describe", help="run the full pipeline; print the JSON result")
    rd.add_argument("text", help="the restricted-English description")
    rd.add_argument("--codex", help="sqlite CODEX path (default: a fresh in-memory seed lexicon)")
    rd.add_argument("--seed", type=int, default=0, help="testgen seed (default: 0)")
    re_ = rsub.add_parser("explain", help="run the pipeline; print the full IR + trace + PCRE + verdict")
    re_.add_argument("text", help="the restricted-English description")
    re_.add_argument("--codex", help="sqlite CODEX path (default: a fresh in-memory seed lexicon)")
    re_.add_argument("--seed", type=int, default=0, help="testgen seed (default: 0)")

    tu = domains.add_parser("tutor", help="The Interactive Tutor (epic #150): the OpenAI-protocol face")
    tsub = tu.add_subparsers(dest="command", required=True)
    ts = tsub.add_parser("serve", help="serve /v1/models + /v1/chat/completions (local-only by default)")
    ts.add_argument("--persist", default="tutor-live", help="session persistence dir (default: tutor-live/)")
    ts.add_argument("--port", type=int, default=8321, help="port (default: 8321)")
    ts.add_argument("--host", default="127.0.0.1", help="bind host (default: 127.0.0.1 — local-only privacy boundary)")
    ts.add_argument("--backend", choices=("none", "ollama"), default="none", help="LLM surface arm (default: none — the deterministic arm, SKIP semantics)")

    ma = domains.add_parser("modela", help="Model A baseline (E1.5): train on the seed corpus / predict")
    msub = ma.add_subparsers(dest="command", required=True)
    mt = msub.add_parser("train", help="train Model A on the seed corpus only and write data/models/model_a.pt")
    mt.add_argument("--epochs", type=int, default=None, help="override the pinned epoch count (default: 200)")
    mp = msub.add_parser("predict", help="one inference on the committed artifact")
    mp.add_argument("text", help="the description to translate")
    mp.add_argument("--weights", help="weights path (default: the committed data/models/model_a.pt)")

    q20p = domains.add_parser("q20", help="20Q world (phase 2): growth dashboard on the seeded CODEX")
    q20sub = q20p.add_subparsers(dest="command", required=True)
    qg = q20sub.add_parser("growth", help="seed the CODEX with the 20Q corpus, render results/phase-2/growth.md")
    qg.add_argument("--out", default="results/phase-2/growth.md", help="output path for the growth dashboard")
    return p


#: The face's endpoints (one line for the serve banner).
MODEL_HINT = "/v1/models + /v1/chat/completions"


def _tutor_serve(args) -> int:
    """Run the OpenAI-protocol face (T1, #151): local-only by default."""

    from pathlib import Path as _Path

    from kainos.tutor.facade import make_server

    backend = None
    if args.backend == "ollama":
        from kainos.lang.llm import OllamaBackend

        backend = OllamaBackend()
    server = make_server(_Path(args.persist), host=args.host, port=args.port, backend=backend)
    print(f"kainos infant serving {MODEL_HINT} at http://{args.host}:{args.port}/v1 (local-only: {args.host == '127.0.0.1'})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    finally:
        server.server_close()
    return 0


def _open_store(db: str) -> SqliteCodexStore:
    parent = Path(db).parent
    if parent != Path("."):
        parent.mkdir(parents=True, exist_ok=True)
    return SqliteCodexStore(db)


def _status_enum(value: str | None) -> EpistemicState | None:
    if value is None:
        return None
    try:
        return EpistemicState(value)
    except ValueError:
        valid = ", ".join(s.value for s in EpistemicState)
        raise CliError(f"unknown status {value!r} (valid: {valid})") from None


def _codex_add(store: SqliteCodexStore, path: str) -> int:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        raise CliError(f"cannot read {path}: {e}") from None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise CliError(f"invalid JSON in {path}: {e}") from None
    try:
        a = Assertion.from_dict(data)
    except (KeyError, TypeError, ValueError) as e:
        raise CliError(f"not a valid assertion (kainos/codex/1): {e}") from None
    store.add(a)
    print(f"added {a.id}")
    return 0


def _codex_query(store: SqliteCodexStore, args: argparse.Namespace) -> int:
    results = store.query(
        subject=args.subject,
        relation=args.relation,
        status=_status_enum(args.status),
    )
    for a in results:
        print(json.dumps(a.to_dict(), sort_keys=True))
    return 0


def _codex_explain(store: SqliteCodexStore, id: str) -> int:
    # explain() never raises: an unknown id prints the {"id": ..., "missing": true}
    # rendering with exit 0 (same contract as the store, plan 10.1).
    print(json.dumps(explain(store, id), indent=2, sort_keys=True))
    return 0


def _codex_dump(store: SqliteCodexStore, out: str | None) -> int:
    d = store.dump()
    text = json.dumps(d, indent=2, sort_keys=True)
    if out is None:
        print(text)
        return 0
    p = Path(out)
    if p.parent != Path("."):
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text + "\n", encoding="utf-8")
    print(f"wrote {len(d['assertions'])} assertions, {len(d['terms'])} terms to {out}", file=sys.stderr)
    return 0


def _ir_validate(path: str) -> int:
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError as e:
        print(f"cannot read {path}: {e}", file=sys.stderr)
        return 1
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"invalid JSON in {path}: {e}", file=sys.stderr)
        return 1
    try:
        validate(data)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    print("OK")
    return 0


def _experiment_list() -> int:
    print(render_listing())
    return 0


def _codex_from_args(codex_path: str | None) -> CodexStore:
    if codex_path is None:
        return default_codex()
    parent = Path(codex_path).parent
    if parent != Path("."):
        parent.mkdir(parents=True, exist_ok=True)
    return SqliteCodexStore(codex_path)


def _regex_describe(args: argparse.Namespace) -> int:
    try:
        result = describe(args.text, _codex_from_args(args.codex), seed=args.seed)
    except ValueError as e:
        print(f"could not parse {args.text!r}: {e}", file=sys.stderr)
        return 1
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0


def _regex_explain(args: argparse.Namespace) -> int:
    try:
        result = describe(args.text, _codex_from_args(args.codex), seed=args.seed)
    except ValueError as e:
        print(f"could not parse {args.text!r}: {e}", file=sys.stderr)
        return 1
    lines: list[str] = []
    lines.append(f"describe: {args.text!r}")
    lines.append("")
    lines.append("IR (resolved dialect tree, generic kainos/ir/1 form):")
    lines.append(json.dumps(to_ir(result.ir), indent=2, sort_keys=True))
    lines.append("")
    lines.append("Resolved trace:")
    if result.resolved_trace:
        for entry in result.resolved_trace:
            lines.append(f"  - {json.dumps(entry, sort_keys=True)}")
    else:
        lines.append("  (no entries)")
    if result.escalation is not None:
        lines.append("")
        lines.append(f"ESCALATION (no regex emitted): {json.dumps(result.escalation, sort_keys=True)}")
    else:
        lines.append("")
        lines.append(f"PCRE: {result.pcre}")
        if result.verdict is not None:
            lines.append(f"Verdict: {result.verdict.summary()}")
            for m in result.verdict.mismatches:
                lines.append(f"  - {json.dumps(m, sort_keys=True)}")
    lines.append("")
    lines.append(f"Confidence: {result.confidence:.2f}")
    print("\n".join(lines))
    return 0


def _modela_train(args: argparse.Namespace) -> int:
    from kainos.llm.train import train_model_a

    print(json.dumps(train_model_a(epochs=args.epochs), indent=2, sort_keys=True))
    return 0


def _modela_predict(args: argparse.Namespace) -> int:
    from kainos.llm.train import predict_model_a

    print(json.dumps(predict_model_a(args.text, weights_path=args.weights), indent=2, sort_keys=True))
    return 0


def _q20_growth(args: argparse.Namespace) -> int:
    from kainos.codex.memory import InMemoryCodexStore
    from kainos.q20 import load_corpus, load_questions, seed
    from kainos.q20.dashboard import write_growth

    store = InMemoryCodexStore()
    stats = seed(store)
    out = write_growth(store, load_corpus(), load_questions(), args.out)
    print(f"seeded {stats['total']} assertions ({stats['concepts']} concepts)")
    print(f"wrote {out}")
    return 0


def _experiment_run(args: argparse.Namespace) -> int:
    try:
        exps = selected(name=args.name, all=args.all, phase=args.phase)
    except LookupError as e:
        print(str(e), file=sys.stderr)
        return 1
    _, rc = run_experiments(exps, Path(args.results_dir))
    return rc


def _experiment_report(args: argparse.Namespace) -> int:
    rows = load_results(Path(args.results_dir), args.phase)
    if not rows:
        where = f"for phase {args.phase}" if args.phase is not None else ""
        print(f"no persisted results {where} under {args.results_dir}/", file=sys.stderr)
        return 1
    results = [
        Result(
            name=d["name"],
            passed=d["passed"],
            value=d["value"],
            evidence=[Path(p) for p in d.get("evidence", [])],
            config=d.get("config", {}),
            threshold=d.get("threshold"),
        )
        for d in rows
    ]
    text = render(results)
    if args.out is None:
        print(text)
        return 0
    p = Path(args.out)
    if p.parent != Path("."):
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text + "\n", encoding="utf-8")
    print(f"wrote report for {len(results)} experiment(s) to {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
