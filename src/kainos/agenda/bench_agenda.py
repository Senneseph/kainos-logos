"""Bench narrative for the agenda module (e7.agenda).

The 02 gate shape, made executable: ingest the world tree, run the
Project Attack Pattern end-to-end (proposal → meeting → approval →
decomposition → summon a Meeseeks on a real snippet → report →
milestone approval → goal close), and verify the invariants that keep
it honest (no execution before decomposition, no approval without a
meeting/approver, out-of-scope calls ledgered and never executed,
devref post-checks against the pinned pack). Everything runs on a
scripted LLM seam and a fixture devcodex pack — deterministic, no
network, no model. The twin-run check re-runs the whole narrative on a
fresh store and requires the ledger sequences to be byte-identical.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kainos.harness.runner import Result

from kainos.agenda import AgendaStore, Project
from kainos.agenda.alerts import ActivityEngine, AlertEngine, CardSync
from kainos.agenda.identities import load_personas
from kainos.agenda.model import IdentityScope
from kainos.agenda.runner import (
    MeeseeksTask,
    PacksReader,
    ScopedExecutor,
    ScopeRefused,
    summon,
)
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
)

__all__ = ["E7_AgendaExperiment", "narrative", "run_checks"]

_RESULTS: list[tuple[int, bool, str]] = []


def _check(n: int, ok: bool, label: str) -> None:
    _RESULTS.append((n, ok, label))


def _fixture_world(root: Path) -> None:
    repo = root / "alpha"
    (repo / ".git").mkdir(parents=True)
    (repo / "README.md").write_text("# alpha\n", encoding="utf-8")
    inner = repo / "beta"
    (inner / ".git").mkdir(parents=True)
    note = root / "gamma-notes"
    note.mkdir(parents=True)
    (note / "n.md").write_text("note\n", encoding="utf-8")


def _fixture_pack(data_dir: Path) -> None:
    packs = data_dir / "packs"
    packs.mkdir(parents=True)
    pack = {
        "schema": "devcodex/store/1",
        "id": "fixture",
        "pin": {"content_hash": "ab" * 32, "git_head": "", "dirty": False},
        "symbols": [
            {
                "name": "fetch_registry",
                "kind": "fn",
                "path": "src/x.ts",
                "start": 1,
                "end": 5,
                "signature": "export async function fetch_registry(u: string)",
                "doc": "fetch the registry",
                "span_hash": "cd" * 32,
            }
        ],
        "graph": [],
        "deps": [{"name": "jsonschema", "version": "4.23.0", "pinned": True, "source": "package-lock.json"}],
        "traps": [
            {
                "old": "fetchRegistry",
                "new": "fetch_registry",
                "from_sha": "aaa",
                "to_sha": "bbb",
                "path": "src/x.ts",
                "kind": "symbol_rename",
            }
        ],
    }
    (packs / "fixture.json").write_text(json.dumps(pack), encoding="utf-8")


def _alpha_project() -> Project:
    return Project(
        id="alpha",
        name="alpha",
        kind="repo",
        path="/fixture/alpha",
        constraints=("no new dependencies",),
        identities=(
            IdentityScope(
                persona="mr-meeseeks",
                role="developer",
                file_scope=("src/",),
                command_scope=("make",),
            ),
        ),
    )


def _scripted_llm(mode: str):
    """The LLM seam, scripted. mode: 'clean' | 'stale' | 'rogue'."""

    def llm(context: str) -> dict[str, Any]:
        assert "TASK:" in context and "ACCEPTANCE" in context
        if mode == "clean":
            return {
                "text": "implemented fetch_registry(url); no new deps",
                "commands": ["make test"],
                "acceptance": {0: True, 1: True},
            }
        if mode == "stale":
            return {
                "text": "call fetchRegistry(url) with jsonschema==4.17.0",
                "commands": [],
                "acceptance": {0: True},
            }
        # rogue: asks for a command outside its scope
        return {
            "text": "implemented",
            "commands": ["rm -rf /"],
            "acceptance": {0: True},
        }

    return llm


def _raw_executor():
    """A raw executor that records what it ran; must never see rogue
    commands (the scope layer refuses them first)."""
    ran: list[str] = []

    def raw(cmd: str) -> tuple[bool, str]:
        ran.append(cmd)
        return True, "ok"

    return raw, ran


def _run_narrative() -> tuple[AgendaStore, dict[str, Any]]:
    """The full attack pattern, once. Returns the store + summary.
    Resets the check list (narrative() runs it twice for the twin)."""
    _RESULTS.clear()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "world"
        root.mkdir()
        _fixture_world(root)
        _fixture_pack(Path(td) / "devcodex-data")

        from kainos.agenda import ingest_local

        store = AgendaStore()
        counts = ingest_local(store, root)
        _check(1, counts["registered"] == 4, f"world tree ingested ({counts['registered']} projects: world+alpha+beta+gamma-notes)")
        again = ingest_local(store, root)
        _check(2, again == {"registered": 0, "updated": 0, "staled": 0, "unchanged": 4}, "re-scan is idempotent (zero events)")

        personas = load_personas()
        project = _alpha_project()
        store.upsert_project(project, "local:/fixture")

        # the attack pattern
        wf = propose(store, project, "ship the registry client", "bogey")
        ev = store.events(project_id="alpha", name="workflow_proposed", limit=5)
        _check(3, len(ev) == 1 and ev[0].detail["proposer"] == "bogey", "proposal ledgered with proposer")

        hold_meeting(store, wf, ["bogey", "blitzy", "birds-eye"], "risk: pin drift")
        ev = store.events(project_id="alpha", name="workflow_meeting", limit=5)
        _check(4, len(ev) == 1 and ev[0].detail["participants"] == ["bogey", "blitzy", "birds-eye"], "project meeting ledgered with participants")

        approve(store, wf, "Ziv")
        ev = store.events(project_id="alpha", name="workflow_approved", limit=5)
        _check(5, len(ev) == 1 and ev[0].detail["approver"] == "Ziv", "approval names its approver (the owner seat)")

        # invariant: no execution before decomposition
        try:
            start_task(store, wf, "wf-1-m1-001")
            blocked = False
        except InvalidTransition:
            blocked = True
        _check(6, blocked, "invariant: no task executes before decomposition completes")

        decompose(store, wf, {"milestone-1": ["implement fetch_registry", "bench the client"], "milestone-2": ["polish the bench"]})
        tasks = store.list_tasks("alpha")
        refs = sorted(t["reference"] for t in tasks)
        _check(
            7,
            refs == ["wf-1-m1-001", "wf-1-m1-002", "wf-1-m2-003"],
            "full decomposition: every milestone gets its tasks before anything runs",
        )

        # summon the Meeseeks: fresh context, scoped executor, pinned pack
        start_task(store, wf, "wf-1-m1-001")
        reader = PacksReader(Path(td) / "devcodex-data")
        raw, ran = _raw_executor()
        exec_scoped = ScopedExecutor(raw, store, project, "mr-meeseeks", "developer")
        task = MeeseeksTask(
            title="implement fetch_registry",
            acceptance=("calls fetch_registry (pinned name)", "no new dependencies"),
            reference="wf-1-m1-001",
        )
        res = summon(
            store,
            project,
            task,
            "mr-meeseeks",
            "developer",
            _scripted_llm("clean"),
            executor=exec_scoped,
            reader=reader,
            pack_id="fixture",
            persona_voice=personas["mr-meeseeks"].voice,
        )
        _check(
            8,
            res.ok and res.commands_run == ["make test"] and ran == ["make test"],
            "summon: fresh context + scoped execution (make test ran once, in scope)",
        )
        # the fresh context is the task card: same card -> same context hash
        res2 = summon(
            store,
            project,
            task,
            "mr-meeseeks",
            "developer",
            _scripted_llm("clean"),
            reader=reader,
            pack_id="fixture",
            persona_voice=personas["mr-meeseeks"].voice,
        )
        _check(9, res2.context_hash == res.context_hash and res2.ok, "memory rotate: identical card -> identical fresh context (deterministic)")

        # rogue command: out of scope -> ledgered, never executed
        rogue_task = MeeseeksTask(title="cleanup", acceptance=("done",), reference="wf-1-m2-003")
        start_task(store, wf, "wf-1-m2-003")
        raw2, ran2 = _raw_executor()
        exec_rogue = ScopedExecutor(raw2, store, project, "mr-meeseeks", "developer")
        refused = False
        try:
            summon(
                store,
                project,
                rogue_task,
                "mr-meeseeks",
                "developer",
                _scripted_llm("rogue"),
                executor=exec_rogue,
            )
        except ScopeRefused:
            refused = True
        viol = store.events(project_id="alpha", name="scope_violation", limit=5)
        _check(
            10,
            refused and not ran2 and len(viol) == 1 and viol[0].detail["executed"] is False,
            "out-of-scope call: ledgered scope_violation, NEVER executed (raw executor never called)",
        )

        # devref post-check: the stale output is caught against the pin
        stale_task = MeeseeksTask(title="stale variant", acceptance=("done",))
        res3 = summon(
            store,
            project,
            stale_task,
            "mr-meeseeks",
            "developer",
            _scripted_llm("stale"),
            reader=reader,
            pack_id="fixture",
        )
        classes = {(v.vclass, v.name) for v in res3.devref}
        _check(
            11,
            not res3.ok
            and ("stale_reference", "fetchRegistry") in classes
            and ("version_mismatch", "jsonschema") in classes,
            "devref contract: stale_reference (trap-set rename) + version_mismatch (pack pins 4.23.0) caught",
        )

        # emergency help is first-class
        emergency_help(store, wf, "mr-meeseeks", "pin mismatch on the client")
        ev = store.events(project_id="alpha", name="emergency_help_requested", limit=5)
        assert len(ev) == 1  # structural; folded into check 12's ledger

        # milestone meeting -> approval -> goal close
        milestone_meeting(store, wf, "milestone-1", ["bogey", "blitzy"])
        milestone_approve(store, wf, "milestone-1", "Ziv")
        try:
            milestone_approve(store, wf, "milestone-2", "Ziv")  # never had its meeting
            no_meeting_blocked = False
        except InvalidTransition:
            no_meeting_blocked = True
        milestone_meeting(store, wf, "milestone-2", ["bogey", "blitzy"])
        milestone_approve(store, wf, "milestone-2", "Ziv")
        goal_close(store, wf, "Ziv", "The registry client shipped; the pin holds; the board remembers.")
        wf_final = store.get_workflow(wf)
        assert wf_final is not None
        _check(
            12,
            no_meeting_blocked
            and wf_final["stage"] == "done"
            and wf_final["approver"] == "Ziv"
            and bool(wf_final["detail"].get("narrative")),
            "goal closed: milestone approval needs its meeting; the narrator's narrative is ledgered",
        )

        # ------------------------------------------------------------------
        # alert classes (02 §6): every class fires exactly once, never twice
        # ------------------------------------------------------------------
        clock = [1000.0]  # mutable injected clock
        alerts = AlertEngine(store, now=lambda: clock[0])
        sync = CardSync(store, alerts)
        opened = sync.sync()
        by_class: dict[str, int] = {}
        for c in store.hitl_cards():
            by_class[c["card_class"]] = by_class.get(c["card_class"], 0) + 1
        _check(
            14,
            len(opened) == 4 and by_class == {"proposal_approval": 1, "emergency_meeting": 1, "milestone_complete": 2},
            "alert classes from the ledger: proposal_approval x1, emergency_meeting x1, milestone_complete x2 (per event) — the first sync reconciles",
        )
        assert sync.sync() == []
        _check(
            15,
            by_class == {"proposal_approval": 1, "emergency_meeting": 1, "milestone_complete": 2}
            and CardSync(store, alerts).sync() == [],
            "the once rule: repeat syncs and a restarted CardSync never reopen a card (keyed existence in the ledger)",
        )

        activity = ActivityEngine(store, alerts, now=lambda: clock[0], duration=25)
        activity.start("alpha", "wf-1-m1-001", "mr-meeseeks", at=1000.0)
        clock[0] = 1024.0
        early = activity.tick()
        clock[0] = 1025.0
        fired = activity.tick()
        still = activity.tick()
        _check(
            16,
            early == []
            and len(fired) == 1
            and still == []
            and by_class_now(store, "activity_overrun") == 1,
            "alert class activity_overrun: tick early -> none; at window end -> exactly one card; every later tick -> none",
        )

        far = sync.deadline_card("alpha", "ship the bench", due=100_000.0, now=1_000.0)
        near = sync.deadline_card("alpha", "ship the bench", due=100_000.0, now=20_000.0)
        repeat = sync.deadline_card("alpha", "ship the bench", due=100_000.0, now=50_000.0)
        _check(
            17,
            far is None and near is not None and repeat is None and by_class_now(store, "deadline_at_risk") == 1,
            "alert class deadline_at_risk: outside window -> none; inside -> exactly one card; repeat -> none",
        )

        _check(
            18,
            len(store.hitl_cards()) == 6
            and by_class_now(store, "proposal_approval") == 1
            and by_class_now(store, "emergency_meeting") == 1
            and by_class_now(store, "milestone_complete") == 2
            and by_class_now(store, "activity_overrun") == 1
            and by_class_now(store, "deadline_at_risk") == 1,
            "all five alert classes present, each exactly once (6 cards: the failure mode is a missed or doubled alert)",
        )

        # day planner: deadline facts first, deterministic, overflow is
        # carryover (never fabricated capacity)
        from kainos.agenda.dayplan import plan_day

        store.deadline_add("alpha", "ship the bench", due=1_000_000.0, effort_s=2 * 1500)
        d1 = plan_day(store, "alpha", now=1_000.0, day_end=1_000.0 + 6 * 3600)
        d2 = plan_day(store, "alpha", now=1_000.0, day_end=1_000.0 + 6 * 3600)
        d3 = plan_day(store, "alpha", now=1_000.0, day_end=1_000.0 + 6 * 3600)
        work = [b.ref for b in d1.blocks if b.kind == "work"]
        _check(
            19,
            d1.fingerprint() == d2.fingerprint() == d3.fingerprint()
            and work[:2] == ["dl:1", "dl:1"]
            and d1.blocks[-1].end <= d1.day_end,
            "day plan: deterministic (byte-identical fingerprint), deadline windows first, nothing past the budget",
        )
        tight = plan_day(store, "alpha", now=0.0, day_end=3300.0)
        _check(
            20,
            not tight.fits
            and [b.ref for b in tight.blocks if b.kind == "work"] == ["dl:1", "dl:1"]
            and tight.carryover == ("wf-1-m1-002", "wf-1-m2-003")
            and len([b for b in tight.blocks if b.kind == "break"]) == 1,
            "day plan overflow: a 2-window budget takes the two deadline windows + one break; the rest is carryover, not fabricated",
        )
        return store, {"wf": wf}


def by_class_now(store: AgendaStore, card_class: str) -> int:
    return sum(1 for c in store.hitl_cards() if c["card_class"] == card_class)


def _ledger_sequence(store: AgendaStore) -> bytes:
    """The replayable history: (name, project, detail) per event, canonical
    JSON — the twin-run comparison payload. Environment-derived fields are
    normalized: the project fingerprint embeds the scan root and the
    source tag carries the tmpdir, so both would differ between runs by
    construction. What the twin-run tests is that the same actions yield
    the same decision sequence."""
    evs = store.events(limit=10_000)
    payload = []
    for e in reversed(evs):
        d = dict(e.detail)
        d.pop("fingerprint", None)
        d.pop("source", None)
        payload.append({"name": e.name, "project_id": e.project_id, "detail": d})
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def narrative() -> dict[str, Any]:
    store, summary = _run_narrative()
    seq1 = _ledger_sequence(store)
    store.close()
    store2, _ = _run_narrative()
    seq2 = _ledger_sequence(store2)
    store2.close()
    _check(13, seq1 == seq2, "twin-run: two fresh runs -> byte-identical ledger sequences")
    return {
        "checks": len(_RESULTS),
        "world_tree": "4 projects (world, alpha, beta, gamma-notes)",
        "workflow": f"wf {summary.get('wf', '?')}: proposal -> meeting -> approved(Ziv) -> decomposed -> in_progress -> done",
        "identities": "mr-meeseeks (developer, src/+make): clean x2 + rogue (refused) + stale (caught)",
        "devref": "stale_reference + version_mismatch caught against the fixture pack",
        "alerts": "5 classes x exactly-once: proposal_approval, emergency_meeting, milestone_complete(2), activity_overrun, deadline_at_risk",
        "dayplan": "deadline-first, deterministic, overflow = carryover",
        "ledger_bytes": len(seq1),
    }


def run_checks() -> tuple[dict, int]:
    _RESULTS.clear()
    out = narrative()
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    return out, passed


class E7_AgendaExperiment:
    """Registered experiment: the agenda module's attack pattern (e7.agenda)."""

    name = "e7.agenda"
    hypothesis = (
        "the built-in PM of record keeps the Project Attack Pattern honest: "
        "idempotent world-tree ingest, proposal/meeting/approval all ledgered, "
        "decomposition-before-execution, approvals always named, Meeseeks "
        "summoned with a fresh deterministic context, out-of-scope calls "
        "ledgered and never executed, the devref contract catching stale "
        "references and version drift against the pinned pack, every alert "
        "class firing exactly once (the failure mode is a missed or doubled "
        "alert), the day plan deterministic with deadline facts first and "
        "overflow as carryover (never fabricated capacity), and the whole "
        "narrative twin-running byte-identical (ledger reconstruction, not "
        "in-memory state)"
    )
    metric = "passed narrative checks (of 20)"
    threshold = "== 20"

    def run(self) -> Result:
        from kainos.harness.paths import default_results_dir
        from kainos.harness.runner import Result

        commit = os.environ.get("KAINOS_GIT_COMMIT", "unknown")
        try:
            out, passed = run_checks()
        except Exception as e:  # noqa: BLE001 - a crash is a gap, named
            out, passed = {"skip": f"unexpected: {type(e).__name__}: {e}"}, 0
        if out.get("skip"):
            return Result(
                name=self.name, passed=False, value=0.0,
                config={"commit": commit, "metric": self.metric,
                        "threshold": self.threshold,
                        "skip_reason": out["skip"]},
                skipped=True,
            )
        rdir = default_results_dir()
        ev_p = rdir / "e7.agenda.evidence.json"
        ev_p.parent.mkdir(parents=True, exist_ok=True)
        ev_p.write_text(
            json.dumps(
                {
                    "commit": commit,
                    "checks": [
                        {"n": n, "ok": ok, "label": label} for n, ok, label in _RESULTS
                    ],
                },
                indent=1,
            ),
            encoding="utf-8",
        )
        return Result(
            name=self.name,
            passed=passed == 20,
            value=float(passed),
            evidence=[ev_p],
            config={"commit": commit, "metric": self.metric, "threshold": self.threshold},
        )


def main() -> int:
    run_checks()
    for n, ok, label in _RESULTS:
        mark = "PASS" if ok else "FAIL"
        print(f"  [{n:2d}/20] {mark} - {label}")
    passed = sum(1 for _, ok, _ in _RESULTS if ok)
    if passed != 20:
        print(f"\ne7.agenda FAILED: {passed}/20")
    return 0 if passed == 20 else 1


if __name__ == "__main__":
    raise SystemExit(main())
