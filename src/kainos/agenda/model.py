"""Agenda data model (kainos/agenda/1): the project manifest, identity
scopes, and the event ledger. See the organ docstring in ``__init__``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "EVENTS",
    "SCHEMA_ID",
    "AgendaEvent",
    "IdentityScope",
    "Project",
    "fingerprint",
]

SCHEMA_ID = "kainos/agenda/1"

EVENTS = (
    "project_registered",
    "project_updated",
    "project_stale",
    "manifest_updated",
    "task_created",
    "task_updated",
    "task_moved",
    "task_closed",
    "task_created_humanside",
    "task_closed_humanside",
    "workflow_proposed",
    "workflow_meeting",
    "workflow_approved",
    "workflow_decomposed",
    "task_work",
    "milestone_meeting",
    "milestone_approved",
    "goal_approved",
    "emergency_help_requested",
    "meeseeks_summoned",
    "meeseeks_reported",
    "meeseeks_popped",
    "hitl_card_opened",
    "hitl_card_decided",
    "activity_started",
    "activity_alerted",
    "activity_finished",
    "activity_extended",
    "activity_rescheduled",
    "deadline_added",
    "mirror_pushed",
    "mirror_pulled",
    "op_migrated",
    "scope_violation",
)


@dataclass(frozen=True)
class IdentityScope:
    """One persona's granted scope inside one project (02 §3)."""

    persona: str
    role: str
    file_scope: tuple[str, ...] = ()
    command_scope: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "persona": self.persona,
            "role": self.role,
            "file_scope": list(self.file_scope),
            "command_scope": list(self.command_scope),
        }

    @staticmethod
    def from_dict(d: dict[str, Any]) -> IdentityScope:
        return IdentityScope(
            persona=d["persona"],
            role=d["role"],
            file_scope=tuple(d.get("file_scope", ())),
            command_scope=tuple(d.get("command_scope", ())),
        )

    def covers_path(self, path: str) -> bool:
        if not self.file_scope:
            return False
        return any(path == p or path.startswith(p.rstrip("/") + "/") for p in self.file_scope)

    def covers_command(self, command: str) -> bool:
        if not self.command_scope:
            return False
        head = command.split()[0] if command.split() else ""
        return any(head == c or head.startswith(c + "/") for c in self.command_scope)


@dataclass(frozen=True)
class Project:
    """One node of the world tree (a manifest, per kainos/agenda/1)."""

    id: str
    name: str
    kind: str
    path: str = ""
    url: str = ""
    remote: str = ""
    head: str = ""
    parent_id: str = "world"
    workstream_ref: str = ""
    goals: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()
    autonomy_rules: tuple[str, ...] = ()
    identities: tuple[IdentityScope, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
        }
        for k in ("path", "url", "remote", "head", "parent_id", "workstream_ref"):
            v = getattr(self, k)
            if v:
                d[k] = v
        if self.goals:
            d["goals"] = list(self.goals)
        if self.constraints:
            d["constraints"] = list(self.constraints)
        if self.autonomy_rules:
            d["autonomy_rules"] = list(self.autonomy_rules)
        if self.identities:
            d["identities"] = [i.to_dict() for i in self.identities]
        return d

    @staticmethod
    def from_dict(d: dict[str, Any]) -> Project:
        return Project(
            id=d["id"],
            name=d["name"],
            kind=d["kind"],
            path=d.get("path", ""),
            url=d.get("url", ""),
            remote=d.get("remote", ""),
            head=d.get("head", ""),
            parent_id=d.get("parent_id", "world"),
            workstream_ref=d.get("workstream_ref", ""),
            goals=tuple(d.get("goals", ())),
            constraints=tuple(d.get("constraints", ())),
            autonomy_rules=tuple(d.get("autonomy_rules", ())),
            identities=tuple(IdentityScope.from_dict(i) for i in d.get("identities", ())),
        )


def fingerprint(p: Project) -> str:
    """Stable fingerprint of the scan-relevant fields (id/name/kind/path/url/
    remote/head). Drives idempotency: same fingerprint -> no event."""
    payload = json.dumps(
        [p.id, p.name, p.kind, p.path, p.url, p.remote, p.head],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AgendaEvent:
    """One ledgered fact. The ledger is the state's ground truth: replay
    it and the board rebuilds identically."""

    id: int
    name: str
    project_id: str
    detail: dict[str, Any] = field(default_factory=dict)
    at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "project_id": self.project_id,
            "detail": self.detail,
            "at": self.at,
        }
