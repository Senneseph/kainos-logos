"""The identity system (02 §3): personas are skin, scope is skeleton.

An **identity** = ``{name, persona_file, role, model_binding, scope}``.
The persona file (``identities/<name>.md``) holds the character *at the
personality level* — voice, habits, what the character would say on a
board card. **The persona holds no state** — state is the board; swap
the file and the voice changes, the authority doesn't. Authority comes
from the project manifest's capability scope (kainos/agenda/1): which
roles may work the project, in which file/command scope.

The enforcement rule (P11 applied to identities): an out-of-scope call
is a **ledgered ``scope_violation`` event, never executed**.

MRM36 role mapping (its list → the manifest roles): director →
narrator, worker → developer, tester → tester, evaluator → evaluator,
manager → planner, assistant → user, narrator → narrator.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kainos.agenda.model import Project
from kainos.agenda.store import AgendaStore

__all__ = [
    "Persona",
    "ScopeResult",
    "check_scope",
    "default_persona_dir",
    "ledger_violation",
    "load_personas",
]


@dataclass(frozen=True)
class Persona:
    name: str
    role: str
    theme: str
    voice: str


def default_persona_dir() -> Path:
    return Path(__file__).parent / "identities"


def load_personas(directory: Path | None = None) -> dict[str, Persona]:
    """Parse ``identities/*.md``: a ``---`` header block with name/role/
    theme, then the voice text. Deterministic order (sorted by name)."""
    d = directory or default_persona_dir()
    out: dict[str, Persona] = {}
    if not d.is_dir():
        return out
    for f in sorted(d.glob("*.md")):
        text = f.read_text("utf-8")
        name, role, theme = f.stem, "", ""
        voice = text
        if text.startswith("---"):
            parts = text.split("---", 2)
            if len(parts) >= 3:
                for line in parts[1].splitlines():
                    if ":" in line:
                        k, v = line.split(":", 1)
                        k, v = k.strip(), v.strip()
                        if k == "name":
                            name = v
                        elif k == "role":
                            role = v
                        elif k == "theme":
                            theme = v
                voice = parts[2].strip()
        out[name] = Persona(name=name, role=role, theme=theme, voice=voice)
    return out


@dataclass(frozen=True)
class ScopeResult:
    allowed: bool
    reason: str
    detail: dict[str, Any] | None = None


def check_scope(
    project: Project,
    persona: str,
    role: str,
    path: str | None = None,
    command: str | None = None,
) -> ScopeResult:
    """Decide whether ``persona`` in ``role`` may touch ``path``/run
    ``command`` in this project. Empty scope = deny (the manifest's
    identity entries grant; the absence of an entry denies)."""
    entry = next((i for i in project.identities if i.persona == persona and i.role == role), None)
    if entry is None:
        return ScopeResult(False, f"{persona} ({role}) is not bound to project {project.id}")
    if path is not None and not entry.covers_path(path):
        return ScopeResult(False, f"path {path!r} outside file_scope {list(entry.file_scope)}")
    if command is not None and not entry.covers_command(command):
        head = command.split()[0] if command.split() else command
        return ScopeResult(False, f"command {head!r} outside command_scope {list(entry.command_scope)}")
    return ScopeResult(True, "in scope")


def ledger_violation(
    store: AgendaStore,
    project: Project,
    persona: str,
    role: str,
    path: str | None,
    command: str | None,
    result: ScopeResult,
) -> int:
    """The contract's other half: the refusal is a fact. The call is
    NEVER executed — it is only recorded."""
    return store.add_event(
        "scope_violation",
        project.id,
        {
            "persona": persona,
            "role": role,
            "path": path,
            "command": command,
            "reason": result.reason,
            "executed": False,
        },
    )
