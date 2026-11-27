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
from collections.abc import Callable
from dataclasses import dataclass, field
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
# The canonical reference checker lives in kainos.devref (S2.4); the
# runner re-exports it for the identity contract (S1b).

from kainos.devref import (
    DevrefViolation,
    PacksReader,
    check_devref,
)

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
