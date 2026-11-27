"""The day planner — deterministic scheduling over the agenda store.

The "Day Planner" step of the Agenda → Activity → Day Planner → PM
flow. Given the world's open work (deadline facts + open tasks) and a
day budget, it produces an ordered, time-stamped plan of Pomodoro
windows with breaks — **or it reports what fits and what carries over,
never fabricating capacity** (the P11 contract, P3's nearest-viable
shape: a named gap, not a made-up action).

Determinism is the contract: same store state + same clock + same
parameters → byte-identical plan (the ``fingerprint`` is the ledgered
fact). Ordering law:

- deadline windows come before task windows (a deadline is a fact with
  a date; a task is an intention), sorted by (due, id);
- tasks follow in store order (id — the board's own sequence), not by
  any model whim;
- a short break follows every window; the ``long_every``-th break is
  the long break;
- overflow stops at the day budget and is reported as ``carryover`` —
  the plan never claims more than the budget.
"""

from __future__ import annotations

from dataclasses import dataclass

from kainos.agenda.store import AgendaStore

__all__ = ["Block", "DayPlan", "plan_day"]

SHORT_BREAK = 5 * 60
LONG_BREAK = 15 * 60


@dataclass(frozen=True)
class Block:
    start: float
    end: float
    kind: str  # "work" | "break" | "long_break"
    ref: str  # task reference / deadline label / "break"
    label: str = ""


@dataclass(frozen=True)
class DayPlan:
    project_id: str
    now: float
    day_end: float
    window_s: int
    blocks: tuple[Block, ...]
    carryover: tuple[str, ...]
    long_every: int = 4

    def fingerprint(self) -> str:
        import hashlib
        import json

        payload = {
            "project": self.project_id,
            "now": self.now,
            "end": self.day_end,
            "window": self.window_s,
            "blocks": [[b.start, b.end, b.kind, b.ref, b.label] for b in self.blocks],
            "carryover": list(self.carryover),
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @property
    def fits(self) -> bool:
        return not self.carryover

    def render(self) -> str:
        lines = [f"day plan for {self.project_id} ({self.now:.0f} -> {self.day_end:.0f}, window {self.window_s}s)"]
        for b in self.blocks:
            dur = int(b.end - b.start)
            if b.kind == "work":
                lines.append(f"  {b.start:10.0f}-{b.end:10.0f}  {b.ref:24s} {b.label}")
            else:
                lines.append(f"  {b.start:10.0f}-{b.end:10.0f}  ({dur // 60}m break)")
        if self.carryover:
            lines.append(f"  carryover ({len(self.carryover)}): " + ", ".join(self.carryover))
        else:
            lines.append("  everything fits.")
        return "\n".join(lines)


def plan_day(
    store: AgendaStore,
    project_id: str,
    now: float,
    day_end: float,
    window_s: int = 25 * 60,
    long_every: int = 4,
) -> DayPlan:
    """Build the day. Pure function of (store state, now, day_end,
    params) — no writes (publishing is the caller's ledgered act)."""
    if day_end <= now:
        raise ValueError("day_end must be after now")
    if window_s <= 0:
        raise ValueError("window_s must be positive")

    # --- the work queue: deadline windows first, then open task windows
    queue: list[tuple[str, str, int]] = []  # (ref, label, n_windows)
    for d in store.deadlines(project_id=project_id, status="open"):
        if d["due"] < now:
            continue  # already past: the risk card owns it, not the plan
        n = max(1, round(d["effort_s"] / window_s))
        queue.append((f"dl:{d['id']}", d["label"], n))
    for task in store.list_tasks(project_id, status="open"):
        ref = task.get("reference") or f"task:{task['id']}"
        queue.append((ref, task["title"], 1))

    blocks: list[Block] = []
    t = now
    work_done = 0
    for i, (ref, label, n_windows) in enumerate(queue):
        for _ in range(n_windows):
            if t + window_s > day_end:
                # nothing more fits: this item's remainder + every later
                # item is carryover (order preserved, unique)
                seen: set[str] = set()
                carry: list[str] = []
                for x in [ref] + [q[0] for q in queue[i + 1 :]]:
                    if x not in seen:
                        seen.add(x)
                        carry.append(x)
                return DayPlan(
                    project_id=project_id,
                    now=now,
                    day_end=day_end,
                    window_s=window_s,
                    blocks=tuple(blocks),
                    carryover=tuple(carry),
                    long_every=long_every,
                )
            blocks.append(Block(t, t + window_s, "work", ref, label))
            t += window_s
            work_done += 1
            if t >= day_end:
                break  # the day ends exactly on the window: no break fits
            break_s = LONG_BREAK if work_done % long_every == 0 else SHORT_BREAK
            if t + break_s > day_end:
                break  # a break that doesn't fit is dropped, not squeezed
            blocks.append(
                Block(t, t + break_s, "break" if break_s == SHORT_BREAK else "long_break", "break")
            )
            t += break_s

    return DayPlan(
        project_id=project_id,
        now=now,
        day_end=day_end,
        window_s=window_s,
        blocks=tuple(blocks),
        carryover=(),
        long_every=long_every,
    )
