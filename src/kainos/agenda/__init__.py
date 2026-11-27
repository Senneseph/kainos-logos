"""kainos.agenda — the built-in PM of record (workstream 4; 02 spec).

One instance tracks every project on the shelf: ``~/Projects`` dirs and
GitHub repos ingested into a world tree, each with a manifest that binds
its identity scope (who may work it, with what, in what scope). The board
state lives in the module's own SQLite store; Kanboard is a one-way
mirror a human can see. Re-scans are idempotent — drift becomes
``project_updated`` facts, gone projects become ``project_stale``, and
nothing is ever silently deleted.

ADR-0031 is the governance record; the manifest schema is
``specs/agenda_manifest.schema.json`` (kainos/agenda/1).
"""

from __future__ import annotations

from kainos.agenda.alerts import (
    ALERT_CLASSES,
    ActivityEngine,
    AlertEngine,
    AlertError,
    CardSync,
)
from kainos.agenda.dayplan import Block, DayPlan, plan_day
from kainos.agenda.ingest import (
    IngestError,
    ingest,
    ingest_github,
    ingest_local,
    scan_github,
    scan_local,
)
from kainos.agenda.kanboard import KanboardClient, KanboardError
from kainos.agenda.migrate_op import OpClient, OpError, migrate_op
from kainos.agenda.mirror import pull, push
from kainos.agenda.model import (
    EVENTS,
    SCHEMA_ID,
    AgendaEvent,
    IdentityScope,
    Project,
    fingerprint,
)
from kainos.agenda.store import AgendaStore

__all__ = [
    "ALERT_CLASSES",
    "EVENTS",
    "SCHEMA_ID",
    "ActivityEngine",
    "AgendaEvent",
    "AgendaStore",
    "AlertEngine",
    "AlertError",
    "Block",
    "CardSync",
    "DayPlan",
    "IdentityScope",
    "IngestError",
    "KanboardClient",
    "KanboardError",
    "OpClient",
    "OpError",
    "Project",
    "fingerprint",
    "ingest",
    "ingest_github",
    "ingest_local",
    "migrate_op",
    "plan_day",
    "pull",
    "push",
    "scan_github",
    "scan_local",
]
