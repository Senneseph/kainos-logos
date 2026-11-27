"""Project ingest for ``kainos.agenda`` — the world tree builder (02 §1).

Two sources, one contract:
- ``scan_local(root)`` — ``~/Projects`` dirs: git repos become
  ``kind: repo`` (remote + HEAD captured via git), non-repos become
  ``kind: note`` (has markdown) or ``kind: infra``. A repo's immediate
  subdirs that are themselves git repos become child projects (this is
  how ``mod-kl``'s legal-doom / mathematics / retarb / estate join the
  tree under the shelf).
- ``scan_github(user)`` — the public API (no secrets for public repos):
  first-party repos in, forks out by default; include/exclude lists are
  declared by the caller (the owner approves them once, 02 §1).

Per-project manifests (``.kainos/agenda.json`` in the project dir)
override/augment the scanned facts — that file is where the owner binds
the identity scope. Re-scans are idempotent by fingerprint (model.py).
"""

from __future__ import annotations

import json
import re
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from kainos.agenda.model import IdentityScope, Project
from kainos.agenda.store import AgendaStore

__all__ = [
    "IngestError",
    "ingest",
    "ingest_github",
    "ingest_local",
    "scan_github",
    "scan_local",
]

MANIFEST_FILE = ".kainos/agenda.json"
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "target", "dist", "build"}


class IngestError(Exception):
    """A handled ingest failure (bad path, GitHub unreachable, bad manifest)."""


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _git(repo: Path, *args: str) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _read_manifest(dirpath: Path) -> dict[str, Any]:
    mf = dirpath / MANIFEST_FILE
    if not _safe_exists(mf):
        return {}
    try:
        data = json.loads(mf.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise IngestError(f"bad manifest at {mf}: {e}") from e
    if not isinstance(data, dict):
        raise IngestError(f"bad manifest at {mf}: not an object")
    return data


def _merge(m: dict[str, Any]) -> dict[str, Any]:
    """Normalize a manifest fragment into Project-construct kwargs."""
    out: dict[str, Any] = {}
    for k in ("name", "parent_id", "workstream_ref", "kind", "path", "url", "remote", "head"):
        if m.get(k):
            out[k] = m[k]
    for k in ("goals", "constraints", "autonomy_rules"):
        if m.get(k):
            out[k] = tuple(m[k])
    if m.get("identities"):
        out["identities"] = tuple(IdentityScope.from_dict(i) for i in m["identities"])
    return out


def _safe_exists(p: Path) -> bool:
    """A path that cannot be stat-ed (permission denied, vanished) simply
    does not exist — scanning must never crash on a restricted dir."""
    try:
        return p.exists()
    except OSError:
        return False


def _is_dir(p: Path) -> bool:
    """is_dir() that also survives permission-denied (3.12 only swallows
    ENOENT-class errors, not EACCES)."""
    try:
        return p.is_dir()
    except OSError:
        return False


def _has_markdown(dirpath: Path) -> bool:
    """Bounded rglob that prunes junk dirs (a full rglob over .git is slow)."""
    stack = [dirpath]
    while stack:
        d = stack.pop()
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_file() and e.suffix == ".md":
                return True
            if e.is_dir() and e.name not in SKIP_DIRS and not e.name.startswith("."):
                stack.append(e)
    return False


def _project_from_dir(dirpath: Path, parent_id: str, id_override: str | None = None) -> Project:
    mf = _read_manifest(dirpath)
    slug = id_override or mf.get("id") or _slug(dirpath.name)
    is_repo = _safe_exists(dirpath / ".git")
    base: dict[str, Any] = {
        "name": dirpath.name,
        "kind": "repo" if is_repo else ("note" if _has_markdown(dirpath) else "infra"),
        "path": str(dirpath),
        "parent_id": parent_id,
    }
    if is_repo:
        base["remote"] = _git(dirpath, "remote", "get-url", "origin")
        base["head"] = _git(dirpath, "rev-parse", "HEAD")
    merged = _merge(mf)
    # scanned facts win for path; the manifest may set everything else
    merged["path"] = str(dirpath)
    merged.pop("url", None)
    base.update({k: v for k, v in merged.items() if k != "id"})
    return Project(id=slug, **base)


def scan_local(root: Path) -> list[Project]:
    """Scan a projects root. The root itself is not a project; its
    immediate subdirs are (plus git-repo grandchildren of repos).

    Ids are unique by construction: if two dirs slug to the same id
    (e.g. two repos each containing a STYLE-GUIDE subrepo), the later
    claim is disambiguated with its parent's slug (``api-commander-style-guide``)."""
    root = root.resolve()
    if not root.is_dir():
        raise IngestError(f"not a directory: {root}")
    projects: list[Project] = [
        Project(id="world", name="the world", kind="world", path=str(root), parent_id="")
    ]
    used: dict[str, Path] = {"world": root}

    def claim(slug: str, d: Path, parent: str) -> str:
        pid = slug
        while pid in used and used[pid] != d:
            pid = f"{parent}-{pid}"
        used[pid] = d
        return pid

    for d in _iterdirs(root):
        if not _is_dir(d) or d.name.startswith(".") or d.name in SKIP_DIRS:
            continue
        base_slug = _manifest_id(d) or _slug(d.name)
        pid = claim(base_slug, d, "world")
        projects.append(_project_from_dir(d, parent_id="world", id_override=pid))
        if _safe_exists(d / ".git"):
            for sd in _iterdirs(d):
                if _is_dir(sd) and _safe_exists(sd / ".git") and sd.name not in SKIP_DIRS:
                    sslug = _manifest_id(sd) or _slug(sd.name)
                    sid = claim(sslug, sd, pid)
                    projects.append(_project_from_dir(sd, parent_id=pid, id_override=sid))
    return projects


def _iterdirs(root: Path) -> list[Path]:
    """Sorted immediate subdirectories; a dir that cannot be listed
    (permission denied) yields nothing rather than crashing the scan."""
    try:
        return sorted(root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []


def _manifest_id(dirpath: Path) -> str | None:
    """The manifest's explicit id (owner intent), if present and valid."""
    mf = dirpath / MANIFEST_FILE
    if not _safe_exists(mf):
        return None
    try:
        data = json.loads(mf.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return None  # a bad manifest raises later, with the real error
    if isinstance(data, dict) and isinstance(data.get("id"), str) and data["id"]:
        return data["id"]
    return None


GITHUB_FETCH = Callable[[str], list[dict[str, Any]]]


def _github_default(user: str) -> list[dict[str, Any]]:
    url = f"https://api.github.com/users/{user}/repos?per_page=100&type=owner"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "kainos-agenda"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise IngestError(f"GitHub unreachable for user {user!r}: {e}") from e
    if not isinstance(data, list):
        raise IngestError(f"GitHub returned an unexpected shape for {user!r}")
    return data


def scan_github(
    user: str,
    include: tuple[str, ...] | None = None,
    exclude: tuple[str, ...] = (),
    fetch: GITHUB_FETCH | None = None,
) -> list[Project]:
    """Scan a GitHub account. Default rule (02 §1): first-party in,
    forks out. ``include`` restricts to named repos; ``exclude`` always wins."""
    fetch = fetch or _github_default
    try:
        repos = fetch(user)
    except IngestError:
        raise
    except Exception as e:  # a fetcher error is a handled ingest failure
        raise IngestError(f"GitHub scan failed for {user!r}: {e}") from e
    out: list[Project] = []
    for r in sorted(repos, key=lambda r: r.get("name", "")):
        name = r.get("name", "")
        if not name or name in exclude:
            continue
        if include is not None and name not in include:
            continue
        if r.get("fork") and (include is None or name not in include):
            continue  # forks/imports out by default (owner can force via include)
        out.append(
            Project(
                id=_slug(name),
                name=name,
                kind="remote",
                url=r.get("html_url", ""),
                remote=r.get("clone_url", ""),
                parent_id="world",
            )
        )
    return out


def ingest(store: AgendaStore, projects: list[Project], source: str) -> dict[str, int]:
    """Apply a scan to the store: upsert each project, then per-source
    staleness. Returns {registered, updated, staled, unchanged}."""
    seen: set[str] = set()
    counts = {"registered": 0, "updated": 0, "staled": 0, "unchanged": 0}
    for p in projects:
        seen.add(p.id)
        ev = store.upsert_project(p, source)
        counts[{"project_registered": "registered", "project_updated": "updated"}.get(ev, "unchanged")] += 1
    counts["staled"] = len(store.mark_stale(seen, source))
    return counts


def ingest_local(store: AgendaStore, root: Path) -> dict[str, int]:
    root = root.resolve()
    return ingest(store, scan_local(root), f"local:{root}")


def ingest_github(
    store: AgendaStore,
    user: str,
    include: tuple[str, ...] | None = None,
    exclude: tuple[str, ...] = (),
    fetch: GITHUB_FETCH | None = None,
) -> dict[str, int]:
    projects = scan_github(user, include, exclude, fetch)
    # A local checkout wins over its remote original: the working copy is
    # the source of truth, and the remote registers only when no local
    # checkout exists (they would otherwise collide on the slug id).
    known = {p.id for p in store.list_projects()}
    projects = [p for p in projects if p.id not in known]
    return ingest(store, projects, f"github:{user}")
