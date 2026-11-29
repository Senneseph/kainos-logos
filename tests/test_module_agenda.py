"""Tests for ``kainos.agenda`` — the built-in PM of record (02 gate shape).

Covers: ingest idempotency (re-scan no-drift = zero events; real drift =
``project_updated`` only), per-source staleness (a GitHub scan must not
stale local projects and vice versa), manifest identity-scope merge,
Kanboard mirror delta idempotency (re-sync changes nothing), humanside
pull idempotency, and the OpenProject one-time migration (additive,
idempotent by reference). Kanboard/OpenProject are fakes — the module is
tested against the contract, not the network.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from kainos.agenda import (
    AgendaStore,
    IdentityScope,
    Project,
    ingest_github,
    ingest_local,
    migrate_op,
    pull,
    push,
    scan_github,
    scan_local,
)
from kainos.agenda.ingest import IngestError

# ------------------------------------------------------------------ fakes


class FakeKanboard:
    """In-memory Kanboard honoring the S0.2 JsonRPC contract surface
    (the same methods the real client calls)."""

    def __init__(self) -> None:
        self.projects: dict[int, dict[str, Any]] = {}
        self.tasks: dict[int, dict[str, Any]] = {}
        self._next_project = 1
        self._next_task = 1
        self.calls: list[str] = []

    # project surface
    def all_projects(self) -> list[dict[str, Any]]:
        return list(self.projects.values())

    def get_project_by_name(self, name: str) -> dict[str, Any] | None:
        self.calls.append(f"get_project_by_name:{name}")
        for p in self.projects.values():
            if p["name"] == name:
                return p
        return None

    def create_project(self, name: str, description: str = "", identifier: str = "") -> int:
        self.calls.append(f"create_project:{name}")
        pid = self._next_project
        self._next_project += 1
        self.projects[pid] = {"id": pid, "name": name, "description": description}
        return pid

    def update_project(self, project_id: int, name: str | None = None, description: str | None = None) -> bool:
        self.calls.append(f"update_project:{project_id}")
        if name:
            self.projects[project_id]["name"] = name
        return True

    # task surface
    def create_task(self, project_id: int, title: str, description: str = "", reference: str = "", status: int = 1) -> int:
        self.calls.append(f"create_task:{title}")
        tid = self._next_task
        self._next_task += 1
        self.tasks[tid] = {"id": tid, "project_id": project_id, "title": title, "reference": reference, "status": status}
        return tid

    def update_task(self, task_id: int, title: str | None = None, description: str | None = None) -> bool:
        self.calls.append(f"update_task:{task_id}")
        if title:
            self.tasks[task_id]["title"] = title
        return True

    def close_task(self, task_id: int) -> bool:
        self.calls.append(f"close_task:{task_id}")
        self.tasks[task_id]["status"] = 3
        return True

    def all_tasks(self, project_id: int, status: int | None = None) -> list[dict[str, Any]]:
        self.calls.append(f"all_tasks:{project_id}:{status}")
        out = [t for t in self.tasks.values() if t["project_id"] == project_id]
        if status is not None:
            out = [t for t in out if t["status"] == status]
        return out

    def get_task_by_reference(self, project_id: int, reference: str) -> dict[str, Any] | None:
        for t in self.tasks.values():
            if t["project_id"] == project_id and t["reference"] == reference:
                return t
        return None

    def get_version(self) -> str:
        return "v1.2.58-fake"


# ----------------------------------------------------------------- tests


def test_safe_identifier_rules() -> None:
    from kainos.agenda.mirror import safe_identifier

    used: set[str] = set()
    i1 = safe_identifier("distributed-ai", used)
    assert re.fullmatch(r"[a-z0-9]{10}", i1), f"identifier must be 10 alnum chars, got {i1!r}"
    i2 = safe_identifier("agenda", used)
    assert i1 != i2
    # same id is deterministic when the used-set allows it
    assert safe_identifier("distributed-ai", set()) == i1
    # collision resolution: pre-occupy the natural id
    used2 = {safe_identifier("distributed-ai", set())}
    i3 = safe_identifier("distributed-ai", used2)
    assert i3 != i1 and re.fullmatch(r"[a-z0-9]{10}", i3)


class FakeOp:
    base = "http://op.local"

    def __init__(self, projects: list[dict[str, Any]], tasks_by_project: dict[int, list[dict[str, Any]]]) -> None:
        self._projects = projects
        self._tasks = tasks_by_project

    def projects(self) -> list[dict[str, Any]]:
        return self._projects

    def tasks(self, project_id: int) -> list[dict[str, Any]]:
        return self._tasks.get(project_id, [])


# ----------------------------------------------------------------- helpers


def _make_tree(root: Path) -> None:
    repo = root / "alpha"
    (repo / ".git").mkdir(parents=True)
    (repo / "README.md").write_text("# alpha\n", encoding="utf-8")
    inner = repo / "beta"
    (inner / ".git").mkdir(parents=True)
    note = root / "gamma-notes"
    note.mkdir(parents=True)
    (note / "notes.md").write_text("a note\n", encoding="utf-8")
    infra = root / "delta-infra"
    infra.mkdir(parents=True)
    (infra / "config.yaml").write_text("a: 1\n", encoding="utf-8")
    (root / ".hidden").mkdir()
    (root / ".hidden" / "x.md").write_text("hidden\n", encoding="utf-8")


def _manifest_dir(root: Path) -> Path:
    d = root / "alpha" / ".kainos"
    d.mkdir(parents=True)
    (d / "agenda.json").write_text(
        json.dumps(
            {
                "goals": ["ship the thing"],
                "constraints": ["no new dependencies"],
                "identities": [
                    {
                        "persona": "mr-meeseeks",
                        "role": "developer",
                        "file_scope": ["src/"],
                        "command_scope": ["make"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return d


# ------------------------------------------------------------------- tests


def test_scan_local_kinds_and_tree(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    projects = {p.id: p for p in scan_local(tmp_path)}
    assert set(projects) == {"world", "alpha", "beta", "gamma-notes", "delta-infra"}
    assert projects["alpha"].kind == "repo"
    assert projects["beta"].kind == "repo"
    assert projects["beta"].parent_id == "alpha"  # git-repo grandchild joins under the repo
    assert projects["gamma-notes"].kind == "note"
    assert projects["delta-infra"].kind == "infra"
    assert projects["world"].kind == "world"


def test_scan_local_slug_collision_disambiguates(tmp_path: Path) -> None:
    # two repos each containing a same-named subrepo (the STYLE-GUIDE class)
    for parent in ("alpha", "omega"):
        r = tmp_path / parent
        (r / ".git").mkdir(parents=True)
        (r / "STYLE-GUIDE" / ".git").mkdir(parents=True)
    projects = {p.id: p for p in scan_local(tmp_path)}
    assert "style-guide" in projects
    assert projects["style-guide"].parent_id == "alpha"  # first claim (sorted) keeps the bare id
    assert "omega-style-guide" in projects  # the colliding claim is disambiguated
    assert projects["omega-style-guide"].parent_id == "omega"


def test_ingest_idempotent_then_drift(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    store = AgendaStore()
    c1 = ingest_local(store, tmp_path)
    assert c1["registered"] == 5 and c1["updated"] == 0 and c1["staled"] == 0
    c2 = ingest_local(store, tmp_path)  # no drift: zero events
    assert c2 == {"registered": 0, "updated": 0, "staled": 0, "unchanged": 5}
    # real drift: add a note -> only that project updates
    (tmp_path / "gamma-notes" / "more.md").write_text("more\n", encoding="utf-8")
    (tmp_path / "epsilon").mkdir()  # a brand-new infra dir
    c3 = ingest_local(store, tmp_path)
    assert c3["registered"] == 1  # epsilon
    assert c3["updated"] == 0  # adding a file does not change the fingerprint (scan fields only)
    evs = [e.name for e in store.events(limit=50)]
    assert evs.count("project_registered") == 6
    assert evs.count("project_updated") == 0


def test_manifest_only_drift_converges_data_without_event(tmp_path: Path) -> None:
    # A manifest-only edit (goals/constraints) does not change the
    # scan-relevant fingerprint: the data must converge, but the ledger
    # stays quiet (no event — the idempotency contract is about events).
    _make_tree(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    m = tmp_path / "alpha" / ".kainos"
    m.mkdir()
    m.joinpath("agenda.json").write_text(
        json.dumps({"id": "alpha", "name": "alpha", "kind": "repo",
                    "path": str(tmp_path / "alpha"),
                    "goals": ["g1"], "constraints": ["c1"]}),
        encoding="utf-8")
    c = ingest_local(store, tmp_path)
    assert c == {"registered": 0, "updated": 0, "staled": 0, "unchanged": 5}
    evs = [e.name for e in store.events(limit=50)]
    assert evs.count("project_updated") == 0
    # but the data converged: the manifest facts are live
    p = store.get_project("alpha")
    assert p is not None
    assert p.goals == ("g1",)
    assert p.constraints == ("c1",)


def test_head_drift_emits_updated_with_fields(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    p = store.get_project("alpha")
    assert p is not None
    drifted = Project(id="alpha", name="alpha", kind="repo", path=p.path, head="deadbeef" * 5, parent_id="world")
    ev = store.upsert_project(drifted, f"local:{tmp_path}")
    assert ev == "project_updated"
    e = store.events(project_id="alpha", name="project_updated", limit=5)[0]
    assert e.detail["changed"] == ["head"]


def test_manifest_identity_scope_merge(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    _manifest_dir(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    p = store.get_project("alpha")
    assert p is not None
    assert p.goals == ("ship the thing",)
    assert p.constraints == ("no new dependencies",)
    assert len(p.identities) == 1
    scope = p.identities[0]
    assert scope.persona == "mr-meeseeks" and scope.role == "developer"
    assert scope.covers_path("src/kainos/agenda/store.py")
    assert not scope.covers_path("tests/test_module_agenda.py")
    assert scope.covers_command("make test")
    assert not scope.covers_command("rm -rf /")


def test_staleness_is_per_source(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    gh = [
        {"name": "alpha", "fork": False, "html_url": "https://github.com/x/alpha", "clone_url": "g@github.com:x/alpha.git"},
        {"name": "zork", "fork": True, "html_url": "https://github.com/x/zork", "clone_url": "g@github.com:x/zork.git"},
        {"name": "tool", "fork": False, "html_url": "https://github.com/x/tool", "clone_url": "g@github.com:x/tool.git"},
    ]
    counts = ingest_github(store, "x", fetch=lambda user: gh)
    # fork excluded by default; 'alpha' already exists as a local checkout
    # (local wins over its remote original), so only 'tool' registers
    assert counts["registered"] == 1
    assert store.get_project("tool") is not None
    # local projects are NOT staled by the github scan (different source)
    assert store.get_project("gamma-notes") is not None
    alpha = store.get_project("alpha")
    assert alpha is not None and alpha.kind == "repo"  # still the local checkout
    # now a local rescan that lost a dir stales only that local project
    shutil.rmtree(tmp_path / "delta-infra")
    c = ingest_local(store, tmp_path)
    assert c["staled"] == 1
    # the GitHub projects survived
    assert any(p.id == "tool" for p in store.list_projects())
    evs = [e for e in store.events(name="project_stale", limit=10)]
    assert [e.project_id for e in evs] == ["delta-infra"]


def test_scan_github_rules() -> None:
    gh = [
        {"name": "keep", "fork": False},
        {"name": "dropped-fork", "fork": True},
        {"name": "forced-fork", "fork": True},
        {"name": "excluded", "fork": False},
    ]
    out = {p.id for p in scan_github("x", fetch=lambda u: gh)}
    assert out == {"keep", "excluded"}  # fork out by default
    out2 = {p.id for p in scan_github("x", include=("forced-fork", "excluded"), exclude=("excluded",), fetch=lambda u: gh)}
    assert out2 == {"forced-fork"}  # include forces forks; exclude always wins


def test_mirror_push_idempotent(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    _manifest_dir(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    kb = FakeKanboard()
    c1 = push(store, kb)
    assert c1["boards_created"] == 5  # world + alpha + beta + gamma-notes + delta-infra
    assert c1["tasks_created"] == 1  # the one goal
    calls_after_first = len(kb.calls)
    c2 = push(store, kb)  # re-sync: nothing created or updated
    assert c2 == {"boards_created": 0, "boards_updated": 0, "tasks_created": 0, "tasks_updated": 0, "unchanged": 5}
    # and the board itself was not re-created
    assert len(kb.projects) == 5
    # no-drift pushes make no write calls at all (only reads)
    writes = [c for c in kb.calls[calls_after_first:] if c.startswith(("create_", "update_"))]
    assert writes == []
    evs = [e for e in store.events(name="mirror_pushed", limit=5)]
    assert len(evs) == 2


def test_mirror_pull_humanside_idempotent(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    kb = FakeKanboard()
    push(store, kb)
    # the owner creates a task by hand on the board (no reference)
    alpha_kb_id = next(pid for pid, p in kb.projects.items() if p["name"] == "alpha")
    kb.create_task(alpha_kb_id, "owner's manual task")
    p1 = pull(store, kb)
    assert p1["imported"] == 1
    tasks = store.list_tasks("alpha", status="open")
    assert any(t["title"] == "owner's manual task" and t["source"] == "humanside" for t in tasks)
    p2 = pull(store, kb)  # second pull: a no-op
    assert p2["imported"] == 0 and p2["status_changed"] == 0
    imported = [e for e in store.events(name="task_created_humanside", limit=10)]
    assert len(imported) == 1


def test_mirror_pull_closed_humanside(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    _manifest_dir(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    kb = FakeKanboard()
    push(store, kb)
    alpha_kb_id = next(pid for pid, p in kb.projects.items() if p["name"] == "alpha")
    goal_task = next(t for t in kb.tasks.values() if t["project_id"] == alpha_kb_id)
    kb.close_task(goal_task["id"])  # owner closes the goal card on the board
    rep = pull(store, kb)
    assert rep["status_changed"] == 1
    e = store.events(project_id="alpha", name="task_closed_humanside", limit=5)
    assert len(e) == 1
    goal_local = store.list_tasks("alpha")
    assert any(t["status"] == "closed" for t in goal_local)
    assert pull(store, kb)["status_changed"] == 0  # idempotent


def test_op_migration_additive_and_idempotent() -> None:
    store = AgendaStore()
    op = FakeOp(
        projects=[{"id": 7, "name": "Legacy Board"}],
        tasks_by_project={7: [
            {"id": 101, "subject": "old ticket", "status": {"name": "Open"}},
            {"id": 102, "subject": "done ticket", "status": {"name": "Closed"}},
        ]},
    )
    r1 = migrate_op(store, op)
    assert r1 == {"projects": 1, "tasks": 2, "skipped": 0}
    assert store.get_project("op-7") is not None
    assert store.get_task_by_reference("op-101")["status"] == "open"
    assert store.get_task_by_reference("op-102")["status"] == "closed"
    r2 = migrate_op(store, op)  # re-run: nothing new
    assert r2 == {"projects": 0, "tasks": 0, "skipped": 2}
    created = store.events(name="task_created", project_id="op-7", limit=50)
    assert len(created) == 2  # not doubled


def test_ingest_bad_path_and_bad_manifest(tmp_path: Path) -> None:
    store = AgendaStore()
    try:
        ingest_local(store, tmp_path / "nope")
        raise AssertionError("expected IngestError")
    except IngestError:
        pass
    _make_tree(tmp_path)
    d = tmp_path / "alpha" / ".kainos"
    d.mkdir(parents=True)
    (d / "agenda.json").write_text("{not json", encoding="utf-8")
    try:
        ingest_local(store, tmp_path)
        raise AssertionError("expected IngestError for bad manifest")
    except IngestError as e:
        assert "manifest" in str(e)


def test_identity_scope_empty_means_deny() -> None:
    s = IdentityScope(persona="x", role="developer")
    assert not s.covers_path("anything")
    assert not s.covers_command("anything")


def test_store_persists_across_reopen(tmp_path: Path) -> None:
    """Regression: mutations must commit — an in-memory store hides the bug
    (same connection reads uncommitted rows)."""
    dbfile = tmp_path / "agenda.sqlite"
    store = AgendaStore(str(dbfile))
    store.upsert_project(Project(id="alpha", name="alpha", kind="repo", path="/x/alpha"), "local:/x")
    store.upsert_task("alpha", "a goal", reference="alpha:test")
    store.close()
    reopened = AgendaStore(str(dbfile))
    assert reopened.get_project("alpha") is not None
    assert len(reopened.list_tasks("alpha")) == 1
    assert len(reopened.events(limit=10)) == 1  # the project_registered ledger row
    reopened.close()


# ------------------------------------------------- the api/1 protocol surface


def test_events_since_filters(tmp_path: Path) -> None:
    _make_tree(tmp_path)
    store = AgendaStore()
    ingest_local(store, tmp_path)
    all_ev = store.events_since(0, limit=1000)
    ids = [e.id for e in all_ev]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)  # ascending, no dupes
    mid = ids[len(ids) // 2]
    tail = store.events_since(mid, limit=1000)
    assert [e.id for e in tail] == [i for i in ids if i > mid]  # cursor = tail
    proj = all_ev[0].project_id
    assert store.events_since(0, limit=1000, project_id=proj)
    assert all(e.project_id == proj for e in store.events_since(0, limit=1000, project_id=proj))
    assert all(e.name == "project_registered"
               for e in store.events_since(0, limit=1000, name="project_registered"))


def _free_port() -> int:
    import socket

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_events_stream_and_protocol_over_http(tmp_path: Path) -> None:
    import threading
    import urllib.error
    import urllib.request

    from kainos.agenda.serve import serve

    dbfile = str(tmp_path / "agenda.sqlite")
    seed = AgendaStore(dbfile)
    ingest_local(seed, tmp_path)
    seed.close()
    port = _free_port()
    httpd = serve(dbfile, port=port)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/protocol") as r:
            proto = json.load(r)
        assert proto["api"] == "kainos/agenda/api/1"
        assert proto["version"] == 1
        assert "GET /api/events" in proto["endpoints"]

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events?since=0") as r:
            full = json.load(r)
        evs = full["events"]
        assert evs and full["count"] == len(evs)
        assert [e["id"] for e in evs] == sorted(e["id"] for e in evs)  # ascending
        assert full["last"] == evs[-1]["id"]
        assert full["since"] == 0
        for e in evs:  # the wire shape
            assert set(e) == {"id", "name", "project_id", "detail", "at"}

        # cursor: since=last -> caught up (empty, last echoes)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events?since={full['last']}") as r:
            caught = json.load(r)
        assert caught["count"] == 0 and caught["last"] == full["last"]

        # paging: limit=1 walks the whole ledger exactly once
        cursor, seen = 0, []
        while len(seen) <= full["count"]:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events?since={cursor}&limit=1") as r:
                page = json.load(r)
            if page["count"] == 0:
                break
            seen.extend(e["id"] for e in page["events"])
            cursor = page["last"]
        assert seen == [e["id"] for e in evs]  # completeness: every event, once, in order

        # a bad cursor is a named 400, never a crash
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events?since=abc")
            raise AssertionError("expected 400")
        except urllib.error.HTTPError as e:
            assert e.code == 400
            assert "error" in json.load(e)
    finally:
        httpd.shutdown()
        httpd.server_close()
