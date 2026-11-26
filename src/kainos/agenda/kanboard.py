"""Thin JsonRPC client for the Kanboard mirror (S0.2 contract).

The v1.2.58 image serves the API at ``POST <base>/jsonrpc.php`` with
HTTP Basic auth (username ``jsonrpc``, password = the app API token).
**Method names are plain camelCase — there is no object prefix**
(``getVersion`` works; ``app.getVersion`` → "Method not found"). The S1a
adapter stays thin over exactly this contract so the board can be
swapped (ledger 07, row "Kanboard") without touching the module.
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Any

__all__ = ["KanboardClient", "KanboardError"]

DEFAULT_BASE = "http://localhost:8085"


class KanboardError(Exception):
    """A handled Kanboard failure (unreachable, bad auth, JsonRPC error)."""


class KanboardClient:
    def __init__(self, base_url: str = DEFAULT_BASE, token: str = "", user: str = "jsonrpc", timeout: float = 10.0) -> None:
        self.base = base_url.rstrip("/")
        self._auth = base64.b64encode(f"{user}:{token}".encode()).decode("ascii")
        self._timeout = timeout

    def call(self, method: str, params: list[Any] | dict[str, Any] | None = None) -> Any:
        body = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params if params is not None else []},
            ensure_ascii=True,
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base}/jsonrpc.php",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Basic {self._auth}",
                "User-Agent": "kainos-agenda",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
            raise KanboardError(f"kanboard call {method!r} failed: {e}") from e
        if isinstance(payload, dict) and payload.get("error"):
            err = payload["error"]
            raise KanboardError(f"kanboard {method!r}: {err.get('message', err)}")
        return payload.get("result") if isinstance(payload, dict) else payload

    # ------------------------------------------------------------- helpers

    def get_version(self) -> str:
        return str(self.call("getVersion"))

    def all_projects(self) -> list[dict[str, Any]]:
        return self.call("getAllProjects") or []

    def get_project_by_name(self, name: str) -> dict[str, Any] | None:
        """v1.2.58 returns the project object, or ``false`` when absent
        (not a JsonRPC error) — normalize to None."""
        try:
            t = self.call("getProjectByName", [name])
            return t if isinstance(t, dict) else None
        except KanboardError:
            return None

    def create_project(self, name: str, description: str = "", identifier: str = "") -> int:
        """v1.2.58 returns ``false`` (not an error) when the name or
        identifier fails validation — notably **dashes are invalid
        identifiers**. Never accept a falsy result."""
        result = self.call("createProject", [name, description, 0, identifier or None])
        if not isinstance(result, int):
            raise KanboardError(f"createProject rejected (name={name!r}, identifier={identifier!r})")
        return result

    def update_project(self, project_id: int, name: str | None = None, description: str | None = None) -> bool:
        self.call("updateProject", [project_id, name, description])
        return True

    def create_task(
        self,
        project_id: int,
        title: str,
        description: str = "",
        reference: str = "",
        status: int = 1,
    ) -> int:
        result = self.call(
            "createTask",
            {
                "project_id": project_id,
                "title": title,
                "description": description,
                "reference": reference,
                "status": status,
            },
        )
        if not isinstance(result, int):
            raise KanboardError(f"createTask rejected (title={title!r})")
        return result

    def update_task(self, task_id: int, title: str | None = None, description: str | None = None) -> bool:
        self.call("updateTask", {"task_id": task_id, "title": title, "description": description})
        return True

    def close_task(self, task_id: int) -> bool:
        self.call("closeTask", [task_id])
        return True

    def all_tasks(self, project_id: int, status: int | None = None) -> list[dict[str, Any]]:
        params: list[Any] = [project_id]
        if status is not None:
            params.append(status)
        return self.call("getAllTasks", params) or []

    def get_task_by_reference(self, project_id: int, reference: str) -> dict[str, Any] | None:
        try:
            t = self.call("getTaskByReference", [project_id, reference])
            return t if isinstance(t, dict) else None
        except KanboardError:
            return None
