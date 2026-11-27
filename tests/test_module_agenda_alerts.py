"""S1c — alert classes + the Pomodoro activity layer + the service.

The contract under test (02 §6): **every alert class fires exactly once
per fixture and never twice** — the failure mode is a *missed* alert (or
a duplicate that trains the owner to ignore the phone). No card = no
action required; decisions are one-shot.

Plus the service: the JSON API answers the PWA's GETs and the decide
POST, over a real socket, against a temp store.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from kainos.agenda.alerts import (
    ActivityEngine,
    AlertEngine,
    AlertError,
    CardSync,
)
from kainos.agenda.ingest import ingest_local
from kainos.agenda.serve import build_handler
from kainos.agenda.store import AgendaStore
from kainos.agenda.workflow import (
    InvalidTransition,
    approve,
    decompose,
    emergency_help,
    hold_meeting,
    milestone_approve,
    milestone_meeting,
    propose,
    start_task,
    task_report,
)

# ------------------------------------------------------------------ fixtures


@pytest.fixture
def world(tmp_path: Path) -> tuple[AgendaStore, int]:
    """A store with one ingested project and one proposed workflow."""
    store = AgendaStore(str(tmp_path / "agenda.sqlite"))
    counts = ingest_local(store, tmp_path)
    assert counts["registered"] == 1
    project = store.get_project("world")
    assert project is not None
    wf_id = propose(store, project, "sprint one", "bots-master")
    return store, wf_id


class FakeClock:
    def __init__(self, t: float = 0.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t

    def set(self, t: float) -> None:
        self.t = t


def _engines(store: AgendaStore, clock: FakeClock, duration: int = 100) -> tuple[AlertEngine, ActivityEngine]:
    alerts = AlertEngine(store, now=clock)
    activity = ActivityEngine(store, alerts, now=clock, duration=duration)
    return alerts, activity


def _run_to_in_progress(store: AgendaStore, wf_id: int) -> str:
    """Propose → meeting → approve → decompose → start; returns the
    single task reference."""
    hold_meeting(store, wf_id, ["bots-master", "blitzy"])
    approve(store, wf_id, "Ziv")
    decompose(store, wf_id, {"M1": ["task a"]})
    ref = f"wf-{wf_id}-m1-001"
    start_task(store, wf_id, ref)
    return ref


# ------------------------------------------------- the once rule per class


def test_proposal_approval_fires_exactly_once(world: tuple[AgendaStore, int]) -> None:
    store, _ = world
    alerts = AlertEngine(store)
    sync = CardSync(store, alerts)
    opened = sync.sync()
    assert len(opened) == 1
    assert store.hitl_cards(status="open")[0]["card_class"] == "proposal_approval"
    # repeat syncs (restarts, ticks): nothing new
    assert CardSync(store, alerts).sync() == []
    assert sync.sync() == []
    assert len(store.hitl_cards()) == 1
    # one-shot decision
    cid = opened[0]
    alerts.decide(cid, "approve", "Ziv")
    with pytest.raises(AlertError):
        alerts.decide(cid, "reject", "Ziv")


def test_emergency_help_fires_exactly_once(world: tuple[AgendaStore, int]) -> None:
    store, wf_id = world
    alerts = AlertEngine(store)
    sync = CardSync(store, alerts)
    sync.sync()  # the proposal card
    _run_to_in_progress(store, wf_id)
    emergency_help(store, wf_id, "mr-meeseeks", "stuck on the runner")
    opened = sync.sync()
    assert len(opened) == 1
    assert any(c["card_class"] == "emergency_meeting" for c in store.hitl_cards(status="open"))
    assert sync.sync() == []  # the same help event never re-opens


def test_milestone_complete_fires_exactly_once(world: tuple[AgendaStore, int]) -> None:
    store, wf_id = world
    alerts = AlertEngine(store)
    sync = CardSync(store, alerts)
    sync.sync()
    ref = _run_to_in_progress(store, wf_id)
    task_report(store, wf_id, ref, True, "done")
    milestone_meeting(store, wf_id, "M1", ["bots-master", "blitzy"])
    milestone_approve(store, wf_id, "M1", "Ziv")
    opened = sync.sync()
    assert len(opened) == 1
    assert any(c["card_class"] == "milestone_complete" for c in store.hitl_cards(status="open"))
    assert sync.sync() == []


def test_activity_overrun_fires_exactly_once(world: tuple[AgendaStore, int]) -> None:
    store, _ = world
    clock = FakeClock(0.0)
    _, activity = _engines(store, clock)
    aid = activity.start("world", "task a", "mr-meeseeks", at=0.0)
    assert activity.tick() == []            # window not elapsed
    clock.set(99.0)
    assert activity.tick() == []            # one second early
    clock.set(100.0)
    opened = activity.tick()                # elapsed: exactly one card
    assert len(opened) == 1
    card = store.hitl_cards(status="open")[0]
    assert card["card_class"] == "activity_overrun"
    assert card["key"] == f"activity:{aid}:w1"
    clock.set(3600.0)
    assert activity.tick() == []            # ...and never a second (the once rule)
    assert len(store.hitl_cards(status="open")) == 1


def test_activity_extend_starts_a_new_window(world: tuple[AgendaStore, int]) -> None:
    store, _ = world
    clock = FakeClock(0.0)
    _, activity = _engines(store, clock)
    aid = activity.start("world", "task a", "mr-meeseeks", at=0.0)
    clock.set(100.0)
    (cid,) = activity.tick()
    activity.resolve(cid, "extend", "Ziv")  # new window starts at 100
    a = store.activity_get(aid)
    assert a["window"] == 2 and a["started"] == 100.0 and a["alerted"] == 0
    clock.set(199.0)
    assert activity.tick() == []
    clock.set(200.0)
    opened = activity.tick()                # the new window fires once, for itself
    assert len(opened) == 1
    clock.set(500.0)
    assert activity.tick() == []            # window 2 fired once, for itself


def test_activity_finish_closes(world: tuple[AgendaStore, int]) -> None:
    store, _ = world
    clock = FakeClock(0.0)
    _, activity = _engines(store, clock)
    aid = activity.start("world", "task a", "mr-meeseeks", at=0.0)
    clock.set(100.0)
    (cid,) = activity.tick()
    activity.resolve(cid, "finish", "Ziv")
    a = store.activity_get(aid)
    assert a["status"] == "closed" and a["how"] == "finished"
    clock.set(999.0)
    assert activity.tick() == []


def test_activity_reschedule_defers(world: tuple[AgendaStore, int]) -> None:
    store, _ = world
    clock = FakeClock(0.0)
    _, activity = _engines(store, clock)
    aid = activity.start("world", "task a", "mr-meeseeks", at=0.0)
    clock.set(100.0)
    (cid,) = activity.tick()
    activity.resolve(cid, "reschedule", "Ziv", reschedule_at=500.0)
    a = store.activity_get(aid)
    assert a["started"] == 500.0 and a["alerted"] == 0 and a["window"] == 2
    clock.set(599.0)
    assert activity.tick() == []
    clock.set(600.0)
    assert len(activity.tick()) == 1


def test_unknown_option_and_double_resolve_rejected(world: tuple[AgendaStore, int]) -> None:
    store, _ = world
    clock = FakeClock(0.0)
    alerts, activity = _engines(store, clock)
    activity.start("world", "task a", "mr-meeseeks", at=0.0)
    clock.set(100.0)
    (cid,) = activity.tick()
    with pytest.raises(AlertError):
        alerts.decide(cid, "nap", "Ziv")
    activity.resolve(cid, "finish", "Ziv")
    with pytest.raises(AlertError):
        activity.resolve(cid, "extend", "Ziv")


def test_deadline_card_fires_once_when_in_window(world: tuple[AgendaStore, int]) -> None:
    store, _ = world
    alerts = AlertEngine(store)
    sync = CardSync(store, alerts)
    due = 100000.0
    window = 24 * 3600
    assert sync.deadline_card("world", "file the motion", due=due, now=due - window - 100) is None
    assert sync.deadline_card("world", "file the motion", due=due, now=due - window + 100) is not None
    assert sync.deadline_card("world", "file the motion", due=due, now=due) is None  # the once rule
    assert len(store.hitl_cards(status="open")) == 1


# ------------------------------------------------------------------ the service


def _start_server(tmp_path: Path) -> tuple[ThreadingHTTPServer, AgendaStore]:
    store = AgendaStore(str(tmp_path / "svc.sqlite"))
    ingest_local(store, tmp_path)
    alerts = AlertEngine(store, now=lambda: 1234567000.0)
    activity = ActivityEngine(store, alerts, now=lambda: 1234567000.0)
    # an open card for the API to return
    alerts.open_card(
        "world", "approve proposal: sprint", ["approve", "reject"], "ctx", "proposal_approval", "wf:1:proposal"
    )
    handler = build_handler(store, alerts, activity, None)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, store


def _url(httpd: ThreadingHTTPServer, path: str) -> str:
    return f"http://127.0.0.1:{httpd.server_address[1]}{path}"


def _get_json(httpd: ThreadingHTTPServer, path: str) -> tuple[int, object]:
    with urllib.request.urlopen(_url(httpd, path), timeout=5) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def _post(httpd: ThreadingHTTPServer, path: str, body: dict) -> tuple[int, object]:
    req = urllib.request.Request(
        _url(httpd, path),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def test_service_api_and_decide(tmp_path: Path) -> None:
    httpd, store = _start_server(tmp_path)
    try:
        code, alerts = _get_json(httpd, "/api/alerts")
        assert code == 200
        assert isinstance(alerts, list) and len(alerts) == 1
        code, projects = _get_json(httpd, "/api/projects")
        assert code == 200 and any(p["id"] == "world" for p in projects)
        code, tasks = _get_json(httpd, "/api/tasks?project=world")
        assert code == 200 and isinstance(tasks, list)
        code, health = _get_json(httpd, "/api/health")
        assert code == 200 and health == {"ok": True}
        # decide the card (one-shot)
        cid = int(alerts[0]["id"])
        code, _ = _post(httpd, f"/api/alerts/{cid}/decide", {"option": "approve", "by": "Ziv"})
        assert code == 200
        code, _ = _post(httpd, f"/api/alerts/{cid}/decide", {"option": "reject", "by": "Ziv"})
        assert code == 409  # already decided
        assert store.hitl_cards(status="open") == []
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_service_serves_pwa_shell(tmp_path: Path) -> None:
    httpd, _ = _start_server(tmp_path)
    try:
        code, _ = _get_json(httpd, "/manifest.webmanifest")
        assert code == 200
        with urllib.request.urlopen(_url(httpd, "/app.js"), timeout=5) as r:
            assert r.status == 200
            assert b"api/alerts" in r.read()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_workflow_invariants_still_hold(world: tuple[AgendaStore, int]) -> None:
    store, wf_id = world
    with pytest.raises(InvalidTransition):
        approve(store, wf_id, "Ziv")  # no meeting yet
    hold_meeting(store, wf_id, ["bots-master"])
    approve(store, wf_id, "Ziv")
    with pytest.raises(InvalidTransition):
        start_task(store, wf_id, "nope")  # not decomposed


# ------------------------------------------------------ the Kanboard HITL mirror


class FakeHitlBoard:
    """Just enough of the Kanboard client for the HITL mirror."""

    def __init__(self) -> None:
        self.tasks: dict[int, dict] = {}
        self._next = 1

    def get_project_by_name(self, name: str):
        return {"id": 7, "name": "the world"} if name == "the world" else None

    def get_task_by_reference(self, project_id: int, ref: str):
        for t in self.tasks.values():
            if t["reference"] == ref:
                return t
        return None

    def create_task(self, project_id: int, title: str, description: str = "", reference: str = "", status: int = 1) -> int:
        tid = self._next
        self._next += 1
        self.tasks[tid] = {"id": tid, "title": title, "description": description, "reference": reference, "status": status}
        return tid

    def close_task(self, task_id: int) -> bool:
        self.tasks[task_id]["status"] = 3
        return True


def test_hitl_mirror_to_kanboard(tmp_path: Path) -> None:
    from kainos.agenda.serve import _mirror_hitl

    store = AgendaStore(str(tmp_path / "m.sqlite"))
    ingest_local(store, tmp_path)
    alerts = AlertEngine(store)
    alerts.open_card("world", "approve proposal: x", ["approve"], "ctx", "proposal_approval", "wf:1:proposal")
    board = FakeHitlBoard()
    _mirror_hitl(store, board)
    assert len(board.tasks) == 1
    t = next(iter(board.tasks.values()))
    assert t["title"] == "HITL: approve proposal: x" and t["reference"] == "hitl-1"
    _mirror_hitl(store, board)  # idempotent: no second write
    assert len(board.tasks) == 1
    alerts.decide(1, "approve", "Ziv")
    _mirror_hitl(store, board)  # decided -> closed on the board
    assert board.tasks[1]["status"] == 3
    _mirror_hitl(store, board)  # already closed -> no-op
    assert board.tasks[1]["status"] == 3


# ---------------------------------------------------------- ingest robustness


def test_ingest_survives_permission_denied_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A restricted subdir (the systemd-private-dir class) must be skipped,
    not crash the scan — the service ingests real filesystems. Root in the
    container would ignore chmod, so the denial is simulated at os.stat."""
    import os

    from kainos.agenda.ingest import scan_local

    ok = tmp_path / "fine"
    ok.mkdir()
    (ok / "README.md").write_text("# fine\n", encoding="utf-8")
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "secret.md").write_text("x\n", encoding="utf-8")
    locked_str = str(locked)

    real_stat = os.stat

    def denying_stat(path, *args, **kwargs):
        s_ = os.fspath(path)
        if s_ == locked_str or s_.startswith(locked_str + "/"):
            raise PermissionError(13, "Permission denied", s_)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", denying_stat)
    projects = {p2.id: p2 for p2 in scan_local(tmp_path)}
    assert "world" in projects and "fine" in projects
    # the locked dir itself is skipped; nothing under it leaks in
    assert "locked" not in projects
    assert not any(str(pr.path).startswith(locked_str) for pr in projects.values())


# ------------------------------------------------------------ the day planner


def _day_world(tmp_path: Path) -> AgendaStore:
    store = AgendaStore(str(tmp_path / "day.sqlite"))
    ingest_local(store, tmp_path)
    return store


def test_day_plan_deadline_first_and_deterministic(tmp_path: Path) -> None:
    from kainos.agenda.dayplan import plan_day

    store = _day_world(tmp_path)
    store.upsert_task("world", "task one", reference="T1")
    store.upsert_task("world", "task two", reference="T2")
    store.deadline_add("world", "file the motion", due=100_000.0, effort_s=2 * 1500)
    a = plan_day(store, "world", now=1_000.0, day_end=1_000.0 + 6 * 3600)
    b = plan_day(store, "world", now=1_000.0, day_end=1_000.0 + 6 * 3600)
    assert a.fingerprint() == b.fingerprint()  # deterministic
    work = [bl for bl in a.blocks if bl.kind == "work"]
    # deadline windows come first (two of them: effort 2 windows), then tasks in board order
    assert [w.ref for w in work[:4]] == ["dl:1", "dl:1", "T1", "T2"]
    assert a.fits
    # breaks: every work window is followed by a break unless the day ends
    kinds = [bl.kind for bl in a.blocks]
    assert kinds.count("break") >= 3
    # the long break lands on the 4th work window
    assert "long_break" in kinds


def test_day_plan_overflow_is_carryover_not_fabrication(tmp_path: Path) -> None:
    from kainos.agenda.dayplan import plan_day

    store = _day_world(tmp_path)
    for i in range(10):
        store.upsert_task("world", f"task {i}", reference=f"T{i}")
    # budget fits exactly 2 work windows + 1 break: 1500+300+1500 = 3300s
    a = plan_day(store, "world", now=0.0, day_end=3300.0)
    assert a.fits is False
    work = [bl for bl in a.blocks if bl.kind == "work"]
    assert [w.ref for w in work] == ["T0", "T1"]
    assert a.blocks[-1].end <= a.day_end  # nothing past the budget
    assert a.carryover == ("T2", "T3", "T4", "T5", "T6", "T7", "T8", "T9")


def test_day_plan_past_deadline_goes_to_the_risk_card_not_the_plan(tmp_path: Path) -> None:
    from kainos.agenda.dayplan import plan_day

    store = _day_world(tmp_path)
    store.deadline_add("world", "already late", due=500.0, effort_s=1500)
    store.upsert_task("world", "task", reference="T1")
    a = plan_day(store, "world", now=1_000.0, day_end=10_000.0)
    work = [bl for bl in a.blocks if bl.kind == "work"]
    assert [w.ref for w in work] == ["T1"]  # the late deadline is not scheduled


def test_deadline_risk_sync_from_store_rows(tmp_path: Path) -> None:
    from kainos.agenda.alerts import AlertEngine, deadline_risk_sync

    store = _day_world(tmp_path)
    alerts = AlertEngine(store)
    store.deadline_add("world", "file the motion", due=200_000.0, effort_s=3600)
    assert deadline_risk_sync(store, alerts, now=100.0) == []  # outside the 24h window
    (_cid,) = deadline_risk_sync(store, alerts, now=200_000.0 - 24 * 3600 + 10)
    assert deadline_risk_sync(store, alerts, now=200_000.0) == []  # once, ever
    # a rescheduled deadline (new due) fires once, for itself
    store.deadline_add("world", "file the motion", due=210_000.0, effort_s=3600)
    opened = deadline_risk_sync(store, alerts, now=210_000.0 - 24 * 3600 + 10)
    assert len(opened) == 1
    assert len(store.hitl_cards(status="open")) == 2


def test_cases_deadlines_bridge_feeds_the_risk_cards(tmp_path: Path) -> None:
    """M3.4 seam: matter deadline facts copy into the agenda store
    idempotently, then the existing exactly-once risk sync fires."""
    from kainos.agenda.alerts import AlertEngine, deadline_risk_sync
    from kainos.agenda.cases_bridge import sync_cases_deadlines
    from kainos.cases.store import CasesStore

    # a cases ledger with one matter deadline (ISO date)
    cdb = tmp_path / "cases.sqlite"
    cases = CasesStore(cdb)
    cases.open_matter("Benefits gate", "ga", "senneseph", "q", "2026-11-27")
    cases.add_deadline("matter:benefits-gate", "ssi-runway", "2027-01-15",
                       "memo 05", "2026-11-27")
    cases.close()

    store = _day_world(tmp_path)
    # due 2027-01-15 -> epoch ~1.799e9; sync at a now far outside the
    # window: no card yet
    rep = sync_cases_deadlines(store, cdb, "world", "2026-11-27")
    assert len(rep["copied"]) == 1
    assert rep["copied"][0]["label"] == "cases:benefits-gate:ssi-runway"
    dl = store.deadlines(project_id="world")[0]
    due = dl["due"]

    alerts = AlertEngine(store)
    assert deadline_risk_sync(store, alerts, now=due - 24 * 3600 - 1) == []
    (cid,) = deadline_risk_sync(store, alerts, now=due - 24 * 3600 + 1)
    assert deadline_risk_sync(store, alerts, now=due) == []  # once, ever

    # idempotent re-sync: nothing new, the card does not re-fire
    rep2 = sync_cases_deadlines(store, cdb, "world", "2026-11-28")
    assert rep2["copied"] == []
    assert len(rep2["unchanged"]) == 1
    assert len(store.hitl_cards(status="open")) == 1  # still exactly one

    # a rescheduled deadline (new due) supersedes: the old row closes,
    # the new one may fire once, for itself
    cases = CasesStore(cdb)
    cases.add_deadline("matter:benefits-gate", "ssi-runway", "2027-02-15",
                       "memo 05 revised", "2026-11-28")
    cases.close()
    rep3 = sync_cases_deadlines(store, cdb, "world", "2026-11-28")
    assert len(rep3["copied"]) == 1 and len(rep3["closed"]) == 1
    statuses = {d["label"]: d["status"] for d in store.deadlines(project_id="world")}
    assert statuses["cases:benefits-gate:ssi-runway"] == "open"
    new_due = [d["due"] for d in store.deadlines(project_id="world", status="open")
               if d["label"] == "cases:benefits-gate:ssi-runway"]
    assert len(new_due) == 1 and new_due[0] != due
    (cid2,) = deadline_risk_sync(store, alerts, now=new_due[0] - 24 * 3600 + 1)
    assert cid2 != cid  # the new fact fired once, for itself
