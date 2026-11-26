"""Tests for the S1b layer: the Project Attack Pattern (workflow), the
identity system (scope = skeleton, persona = skin), and the Meeseeks
runner (fresh contexts, scoped execution, the devref contract).

The invariants under test are the ones that keep the program honest:
no task executes before decomposition completes; no approval without a
meeting; every approval names its approver; an out-of-scope call is a
ledgered violation event that is NEVER executed; the devref post-check
catches stale references and version drift against the pinned pack.
"""

from __future__ import annotations

import json
from pathlib import Path

from kainos.agenda import AgendaStore, Project
from kainos.agenda.identities import (
    ScopeResult,
    check_scope,
    ledger_violation,
    load_personas,
)
from kainos.agenda.model import IdentityScope
from kainos.agenda.runner import (
    MeeseeksTask,
    PacksReader,
    ScopedExecutor,
    ScopeRefused,
    check_devref,
    render_task_card,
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
    task_report,
)

DEVELOPER = IdentityScope(persona="mr-meeseeks", role="developer", file_scope=("src/",), command_scope=("make",))
TESTER = IdentityScope(persona="meeseeks-destroyer", role="tester", file_scope=("tests/",), command_scope=("make", "pytest"))


def _project() -> Project:
    return Project(
        id="alpha",
        name="alpha",
        kind="repo",
        path="/alpha",
        constraints=["no new dependencies"],
        identities=(DEVELOPER, TESTER),
    )


def _ok_llm(commands=(), text="done", n_criteria=1):
    def llm(context: str) -> dict:
        assert "TASK:" in context
        return {"text": text, "commands": list(commands), "acceptance": {i: True for i in range(n_criteria)}}

    return llm


# ---------------------------------------------------------------- workflow


def test_attack_pattern_happy_path() -> None:
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    wf = propose(store, proj, "ship it", "bogey")
    hold_meeting(store, wf, ["bogey", "blitzy"])
    approve(store, wf, "Ziv")
    decompose(store, wf, {"m1": ["t1", "t2"]})
    start_task(store, wf, "wf-1-m1-001")
    task_report(store, wf, "wf-1-m1-001", ok=True, detail="green")
    milestone_meeting(store, wf, "m1", ["bogey", "blitzy"])
    milestone_approve(store, wf, "m1", "Ziv")
    goal_close(store, wf, "Ziv", "shipped")
    final = store.get_workflow(wf)
    assert final["stage"] == "done" and final["approver"] == "Ziv"
    names = [e.name for e in store.events(project_id="alpha", limit=100)]
    for expected in (
        "workflow_proposed",
        "workflow_meeting",
        "workflow_approved",
        "workflow_decomposed",
        "task_work",
        "task_updated",
        "milestone_meeting",
        "milestone_approved",
        "goal_approved",
    ):
        assert expected in names, expected


def test_no_execution_before_decomposition() -> None:
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    wf = propose(store, proj, "x", "bogey")
    hold_meeting(store, wf, ["bogey"])
    approve(store, wf, "Ziv")
    try:
        start_task(store, wf, "wf-1-m1-001")
        raise AssertionError("expected InvalidTransition")
    except InvalidTransition as e:
        assert "decomposition" in str(e)


def test_approval_requires_meeting_and_approver() -> None:
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    wf = propose(store, proj, "x", "bogey")
    try:
        approve(store, wf, "Ziv")  # no meeting yet
        raise AssertionError("expected InvalidTransition")
    except InvalidTransition:
        pass
    hold_meeting(store, wf, ["bogey"])
    try:
        approve(store, wf, "")  # no approver
        raise AssertionError("expected InvalidTransition")
    except InvalidTransition as e:
        assert "approver" in str(e)


def test_milestone_approval_requires_its_meeting() -> None:
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    wf = propose(store, proj, "x", "bogey")
    hold_meeting(store, wf, ["bogey"])
    approve(store, wf, "Ziv")
    decompose(store, wf, {"m1": ["t1"], "m2": ["t2"]})
    start_task(store, wf, "wf-1-m1-001")
    milestone_meeting(store, wf, "m1", ["bogey"])
    try:
        milestone_approve(store, wf, "m2", "Ziv")  # m2 never had its meeting
        raise AssertionError("expected InvalidTransition")
    except InvalidTransition as e:
        assert "meeting" in str(e)


def test_decomposition_requires_tasks_on_every_milestone() -> None:
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    wf = propose(store, proj, "x", "bogey")
    hold_meeting(store, wf, ["bogey"])
    approve(store, wf, "Ziv")
    try:
        decompose(store, wf, {"m1": ["t1"], "m2": []})
        raise AssertionError("expected InvalidTransition")
    except InvalidTransition as e:
        assert "without tasks" in str(e)
    try:
        goal_close(store, wf, "Ziv", "early")
        raise AssertionError("expected InvalidTransition")
    except InvalidTransition:
        pass
    # emergency help is allowed from any stage
    emergency_help(store, wf, "mr-meeseeks", "stuck")
    assert store.events(name="emergency_help_requested", limit=5)


# ---------------------------------------------------------------- identities


def test_roster_loads_with_roles() -> None:
    personas = load_personas()
    assert {"bots-master", "mr-meeseeks", "gold-meeseeks", "meeseeks-destroyer", "ninjazz", "blinz", "blitzy", "birdperson", "bogey"} <= set(personas)
    assert personas["mr-meeseeks"].role == "developer"
    assert personas["bots-master"].role == "narrator"
    assert "MEEESEEKS" in personas["mr-meeseeks"].voice.upper() or "meeseeks" in personas["mr-meeseeks"].voice.lower()


def test_scope_deny_by_default_and_grant_by_manifest() -> None:
    proj = _project()
    r = check_scope(proj, "mr-meeseeks", "developer", path="src/kainos/x.py")
    assert r.allowed
    r = check_scope(proj, "mr-meeseeks", "developer", path="tests/test_x.py")
    assert not r.allowed and "file_scope" in r.reason
    r = check_scope(proj, "mr-meeseeks", "developer", command="pytest -q")
    assert not r.allowed and "command_scope" in r.reason
    r = check_scope(proj, "meeseeks-destroyer", "tester", command="pytest -q", path="tests/t.py")
    assert r.allowed
    # an identity bound to the project but in a role not granted
    r = check_scope(proj, "mr-meeseeks", "tester", command="make test")
    assert not r.allowed and "not bound" in r.reason
    # an unbound persona
    r = check_scope(proj, "somebody-else", "developer", path="src/x.py")
    assert not r.allowed


def test_scope_violation_is_ledgered_with_executed_false() -> None:
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    result = check_scope(proj, "mr-meeseeks", "developer", command="rm -rf /")
    assert isinstance(result, ScopeResult) and not result.allowed
    ledger_violation(store, proj, "mr-meeseeks", "developer", None, "rm -rf /", result)
    ev = store.events(name="scope_violation", limit=5)
    assert len(ev) == 1
    assert ev[0].detail["executed"] is False
    assert ev[0].detail["command"] == "rm -rf /"


# ------------------------------------------------------------------ runner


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
                "doc": "",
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


def test_summon_happy_path_reports_and_pops(tmp_path: Path) -> None:
    _fixture_pack(tmp_path)
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    ran: list[str] = []
    executor = ScopedExecutor(lambda c: (ran.append(c), (True, "ok"))[1], store, proj, "mr-meeseeks", "developer")
    task = MeeseeksTask(title="implement", acceptance=("works",), reference="t-1")
    res = summon(store, proj, task, "mr-meeseeks", "developer", _ok_llm(commands=("make test",)), executor=executor)
    assert res.ok and ran == ["make test"]
    ev = [e.name for e in store.events(project_id="alpha", limit=50)]
    assert "meeseeks_summoned" in ev and "meeseeks_reported" in ev and "meeseeks_popped" in ev
    assert store.get_task_by_reference("t-1")["status"] == "closed"


def test_unmet_acceptance_keeps_the_card_open(tmp_path: Path) -> None:
    _fixture_pack(tmp_path)
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")

    def llm(context: str) -> dict:
        return {"text": "partial", "commands": [], "acceptance": {0: True, 1: False}}

    task = MeeseeksTask(title="implement", acceptance=("works", "benched"), reference="t-2")
    res = summon(store, proj, task, "mr-meeseeks", "developer", llm)
    assert not res.ok and res.unmet == ["benched"]
    assert store.get_task_by_reference("t-2")["status"] == "open"
    ev = [e.name for e in store.events(project_id="alpha", limit=50)]
    assert "meeseeks_popped" not in ev  # survival condition unmet -> no pop


def test_scope_enforced_at_the_executor(tmp_path: Path) -> None:
    _fixture_pack(tmp_path)
    store = AgendaStore()
    proj = _project()
    store.upsert_project(proj, "local:/x")
    ran: list[str] = []

    def raw(cmd: str):
        ran.append(cmd)
        return (True, "ok")

    executor = ScopedExecutor(raw, store, proj, "mr-meeseeks", "developer")
    try:
        executor.run("curl http://evil")
        raise AssertionError("expected ScopeRefused")
    except ScopeRefused:
        pass
    assert ran == [], "the raw executor must never see an out-of-scope command"
    assert store.events(name="scope_violation", limit=5)
    # and the in-scope path still works
    assert executor.run("make test") == (True, "ok")
    assert ran == ["make test"]


def test_devref_catches_stale_and_version_drift(tmp_path: Path) -> None:
    _fixture_pack(tmp_path)
    reader = PacksReader(tmp_path)
    stale = check_devref("call fetchRegistry(url) with jsonschema==4.17.0", reader, "fixture")
    classes = {(v.vclass, v.name) for v in stale}
    assert ("stale_reference", "fetchRegistry") in classes
    assert ("version_mismatch", "jsonschema") in classes
    clean = check_devref("call fetch_registry(url)", reader, "fixture")
    assert all(v.vclass != "stale_reference" for v in clean)
    assert not any(v.name == "fetch_registry" for v in clean)  # pinned symbol resolves


def test_devref_unresolved_reference(tmp_path: Path) -> None:
    _fixture_pack(tmp_path)
    reader = PacksReader(tmp_path)
    v = check_devref("result = ghost_function(x)", reader, "fixture")
    assert ("unresolved_reference", "ghost_function") in {(x.vclass, x.name) for x in v}


def test_fresh_context_is_only_the_card(tmp_path: Path) -> None:
    _fixture_pack(tmp_path)
    proj = _project()
    task = MeeseeksTask(title="implement", acceptance=("works",))
    c1 = render_task_card(proj, task, "I'M A MEEESEEKS")
    c2 = render_task_card(proj, task, "I'M A MEEESEEKS")
    assert c1 == c2  # deterministic
    assert "implement" in c1 and "works" in c1 and "no new dependencies" in c1
    assert "I'M A MEEESEEKS" in c1
    # the context is bounded: voice is truncated, no board state leaks in
    assert len(c1) < 2000
