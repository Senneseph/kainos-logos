"""The Meeseeks runner (02 §3/§7): summon → work → report → pop.

Ported from MRM36's pattern, with the two replacements the spec demands:

- **raw command execution → ``command_scope``-enforced execution.**
  Every command an identity wants to run passes ``check_scope`` first;
  a refusal is a ledgered ``scope_violation`` and the command is NEVER
  executed (P11 applied to identities).
- **in-memory state → the board.** A summon is a ledgered fact
  (``meeseeks_summoned``) carrying the full fresh context; the report is
  a ledgered fact with the transcript. Reconnect/resume is ledger
  reconstruction — nothing lives in the LLM's head, which is what lets
  snippets stay small and contexts stay fresh (Memory Rotate
  Multiplicity, made into a rule).

The LLM is a **seam**, not a dependency: ``summon`` takes a callable
``llm(context) -> {"text", "commands", "acceptance"}`` (the host's
model binding). The runner itself is deterministic and testable with a
scripted callable — the bench runs on one.

**The devref identity contract** (06 §developer contract): developer
identities work against pinned references; their output is post-checked
against the devcodex packs for the three violation classes:
``stale_reference`` (a name the pin's trap set says moved),
``unresolved_reference`` (a call target absent from the pinned symbol
index), ``version_mismatch`` (a version in the output that disagrees
with the pinned dependency).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kainos.agenda.identities import check_scope, ledger_violation
from kainos.agenda.model import Project
from kainos.agenda.store import AgendaStore

__all__ = [
    "DevrefViolation",
    "MeeseeksResult",
    "MeeseeksTask",
    "PacksReader",
    "ScopeRefused",
    "ScopedExecutor",
    "check_devref",
    "pop",
    "render_task_card",
    "summon",
]

# ----------------------------------------------------------------- devref


class PacksReader:
    """Reads devcodex packs (plain JSON under ``data/packs/``). The
    platform reads the store directly rather than shelling out —
    deterministic, container-safe, testable."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else Path.home() / "Projects/mod-kl/devcodex/data"

    def _packs(self) -> dict[str, dict[str, Any]]:
        d = self.data_dir / "packs"
        if not d.is_dir():
            return {}
        out: dict[str, dict[str, Any]] = {}
        for f in sorted(d.glob("*.json")):
            try:
                out[f.stem] = json.loads(f.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
        return out

    def packs(self) -> list[str]:
        return sorted(self._packs())

    def symbols(self, pack_id: str) -> set[str]:
        p = self._packs().get(pack_id)
        return {s.get("name", "") for s in (p or {}).get("symbols", []) if s.get("name")}

    def deps(self, pack_id: str) -> list[dict[str, Any]]:
        p = self._packs().get(pack_id)
        return list((p or {}).get("deps", []))

    def traps(self, pack_id: str) -> list[dict[str, Any]]:
        p = self._packs().get(pack_id)
        return list((p or {}).get("traps", []))


@dataclass(frozen=True)
class DevrefViolation:
    vclass: str  # stale_reference | unresolved_reference | version_mismatch
    name: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"class": self.vclass, "name": self.name, "detail": self.detail}


_PY_KEYWORDS = frozenset(
    ["False", "None", "True", "and", "as", "assert", "async", "await", "break", "class", "continue", "def", "del", "elif", "else", "except", "finally", "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try", "while", "with", "yield"]
)
_ALLOWLIST = frozenset(
    ["abs", "all", "any", "bool", "bytes", "bytearray", "dict", "enumerate", "filter", "float", "format", "get", "getattr", "hasattr", "id", "input", "int", "isinstance", "len", "list", "map", "max", "min", "next", "object", "open", "ord", "print", "range", "repr", "set", "setattr", "slice", "sorted", "str", "sum", "tuple", "type", "zip", "ValueError", "KeyError", "TypeError", "RuntimeError", "Exception", "StopIteration", "NotImplementedError", "bytes", "bytearray", "dataclass", "field", "frozenmodel", "frozen", "dataclass_replace", "asdict", "fields", "replace", "is_instance", "kw_only", "match", "case", "NamedTuple", "Field", "default_factory", "InitVar", "KW_ONLY", "MISSING", "__init__", "__post_init__"]
)
_CALL_RE = re.compile(r"(?<![\w.])(?<!def )(?<!class )([A-Za-z_][A-Za-z0-9_]*)\s*\(")


def check_devref(code: str, reader: PacksReader, pack_id: str) -> list[DevrefViolation]:
    """Post-check an identity's output against a pinned pack.
    Deterministic; sorted by (class, name)."""
    out: list[DevrefViolation] = []
    known = reader.symbols(pack_id)
    # 1. stale_reference: the pin's trap set says this name moved
    for t in reader.traps(pack_id):
        if t.get("kind") != "symbol_rename":
            continue
        old = t.get("old", "")
        if old and re.search(rf"(?<![\w.]){re.escape(old)}(?![\w])", code):
            out.append(
                DevrefViolation(
                    "stale_reference",
                    old,
                    f"renamed to {t.get('new', '?')} at pin {t.get('to_sha', '')[:8]}",
                )
            )
    # 2. unresolved_reference: call targets absent from the pinned symbol index
    for name in sorted(set(_CALL_RE.findall(code))):
        if name in known or name in _PY_KEYWORDS or name in _ALLOWLIST:
            continue
        out.append(DevrefViolation("unresolved_reference", name, "not in the pinned symbol index"))
    # 3. version_mismatch: the output pins a version the pack does not
    for dep in reader.deps(pack_id):
        name = dep.get("name", "")
        if not name:
            continue
        m = re.search(rf"{re.escape(name)}\s*(?:==|!=|~=|>=|<=|=|:)\s*[\"']?(\d[\w.+\-]*)", code)
        if m and dep.get("pinned") and m.group(1) != dep.get("version"):
            out.append(
                DevrefViolation(
                    "version_mismatch",
                    name,
                    f"output says {m.group(1)}, pack pins {dep.get('version')} ({dep.get('source', '')})",
                )
            )
    out.sort(key=lambda v: (v.vclass, v.name))
    return out


# --------------------------------------------------------------- executor


class ScopeRefused(Exception):
    """A command failed its scope check. It was ledgered, never executed."""


class ScopedExecutor:
    """Wraps a raw executor with the identity's command_scope. The raw
    executor is NEVER called for an out-of-scope command."""

    def __init__(
        self,
        raw: Callable[[str], tuple[bool, str]],
        store: AgendaStore,
        project: Project,
        persona: str,
        role: str,
    ) -> None:
        self._raw = raw
        self._store = store
        self._project = project
        self._persona = persona
        self._role = role

    def run(self, command: str) -> tuple[bool, str]:
        result = check_scope(self._project, self._persona, self._role, command=command)
        if not result.allowed:
            ledger_violation(self._store, self._project, self._persona, self._role, None, command, result)
            raise ScopeRefused(result.reason)
        return self._raw(command)


# ---------------------------------------------------------------- runner


@dataclass(frozen=True)
class MeeseeksTask:
    """One task card. The acceptance criteria are the survival
    condition: met → report + pop; unmet → the card stays open."""

    title: str
    acceptance: tuple[str, ...]
    reference: str = ""
    context: str = ""


@dataclass
class MeeseeksResult:
    ok: bool
    text: str
    commands_run: list[str] = field(default_factory=list)
    unmet: list[str] = field(default_factory=list)
    devref: list[DevrefViolation] = field(default_factory=list)
    context_hash: str = ""


def render_task_card(project: Project, task: MeeseeksTask, persona_voice: str) -> str:
    """The FRESH context: one task card, the project's constraints, the
    persona's voice. Nothing else — shared state is the board, never
    the LLM's head."""
    parts = [
        f"TASK: {task.title}",
        "ACCEPTANCE (survival condition — all must hold, or the card stays open):",
        *[f"  {i+1}. {c}" for i, c in enumerate(task.acceptance)],
    ]
    if task.context:
        parts.append(f"NOTES: {task.context}")
    if project.constraints:
        parts.append("PROJECT CONSTRAINTS:")
        parts.extend(f"  - {c}" for c in project.constraints)
    if persona_voice:
        parts.append(f"VOICE (first 200 chars): {persona_voice[:200]}")
    return "\n".join(parts)


def summon(
    store: AgendaStore,
    project: Project,
    task: MeeseeksTask,
    persona: str,
    role: str,
    llm: Callable[[str], dict[str, Any]],
    executor: ScopedExecutor | None = None,
    reader: PacksReader | None = None,
    pack_id: str | None = None,
    persona_voice: str = "",
) -> MeeseeksResult:
    """Summon an identity for one task card (fresh context), run the
    scoped commands, post-check the output against the pinned pack,
    apply the survival condition, and ledger it all."""
    context = render_task_card(project, task, persona_voice)
    ctx_hash = hashlib.sha256(context.encode("utf-8")).hexdigest()[:16]
    store.add_event(
        "meeseeks_summoned",
        project.id,
        {"persona": persona, "role": role, "task": task.reference or task.title, "context_hash": ctx_hash},
    )

    reply = llm(context)
    text = str(reply.get("text", ""))
    commands = [str(c) for c in reply.get("commands", [])]
    acceptance: dict[int, bool] = {int(k): bool(v) for k, v in (reply.get("acceptance") or {}).items()}

    commands_run: list[str] = []
    if executor is not None:
        for cmd in commands:
            ok, _out = executor.run(cmd)  # ScopeRefused propagates — never executed
            if ok:
                commands_run.append(cmd)

    devref: list[DevrefViolation] = []
    if reader is not None and pack_id:
        devref = check_devref(text, reader, pack_id)

    unmet = [task.acceptance[i] for i in range(len(task.acceptance)) if not acceptance.get(i, False)]
    ok = not unmet and not devref

    if task.reference:
        title = task.title
        store.upsert_task(project.id, title, reference=task.reference, status="closed" if ok else "open")

    store.add_event(
        "meeseeks_reported",
        project.id,
        {
            "persona": persona,
            "task": task.reference or task.title,
            "ok": ok,
            "unmet": unmet,
            "commands_run": commands_run,
            "devref": [v.to_dict() for v in devref],
            "transcript": {"context": context, "text": text},
        },
    )
    if ok:
        store.add_event(
            "meeseeks_popped",
            project.id,
            {"persona": persona, "task": task.reference or task.title, "reason": "acceptance met"},
        )
    return MeeseeksResult(
        ok=ok,
        text=text,
        commands_run=commands_run,
        unmet=unmet,
        devref=devref,
        context_hash=ctx_hash,
    )


def pop(store: AgendaStore, project_id: str, persona: str, task_ref: str, reason: str) -> None:
    """Idle timeout / owner dismissal — the 23-hour rule, with a clock."""
    store.add_event("meeseeks_popped", project_id, {"persona": persona, "task": task_ref, "reason": reason})
