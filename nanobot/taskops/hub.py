"""Task hub and daily board management for human/bot collaboration."""

from __future__ import annotations

import json
import os
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TASK_STATUSES = {"todo", "in_progress", "blocked", "done", "failed"}
OWNER_TYPES = {"human", "bot"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


class TaskHub:
    """Simple JSON-backed task hub for project operations."""

    def __init__(self, taskops_dir: Path):
        self.taskops_dir = taskops_dir
        self.tasks_path = taskops_dir / "tasks.json"
        self.schema_path = taskops_dir / "tasks.schema.json"
        self.lock_path = taskops_dir / "tasks.lock"
        self.boards_dir = taskops_dir.parent / "boards"
        self._lock = threading.RLock()

    @classmethod
    def discover(cls, repo_root: Path) -> "TaskHub":
        env_dir = os.getenv("B_NANOBOT_BRIDGE_TASKOPS_DIR")
        if env_dir:
            return cls(Path(env_dir).expanduser())
        return cls(repo_root / "b-nanobot-bridge" / "taskops")

    def ensure_files(self) -> None:
        self.taskops_dir.mkdir(parents=True, exist_ok=True)
        self.boards_dir.mkdir(parents=True, exist_ok=True)
        if not self.schema_path.exists():
            self.schema_path.write_text(
                json.dumps(_default_schema(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        if not self.tasks_path.exists():
            self.tasks_path.write_text(
                json.dumps(_default_tasks(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    def load(self) -> dict[str, Any]:
        self.ensure_files()
        with self._io_lock():
            data = self._read_unlocked()
            self._validate(data)
            return data

    def save(self, data: dict[str, Any]) -> None:
        self._validate(data)
        with self._io_lock():
            self._write_unlocked(data)

    def list_tasks(
        self,
        *,
        status: str | None = None,
        owner_type: str | None = None,
    ) -> list[dict[str, Any]]:
        data = self.load()
        tasks = data.get("tasks", [])
        result = []
        for task in tasks:
            if status and task.get("status") != status:
                continue
            if owner_type and task.get("ownerType") != owner_type:
                continue
            result.append(task)
        return sorted(result, key=lambda t: (t.get("priority", 99), t.get("createdAt", "")))

    def counts(self) -> dict[str, int]:
        tasks = self.load().get("tasks", [])
        counts = {status: 0 for status in TASK_STATUSES}
        for task in tasks:
            status = task.get("status", "todo")
            counts[status] = counts.get(status, 0) + 1
        counts["total"] = len(tasks)
        return counts

    def add_task(
        self,
        *,
        title: str,
        owner_type: str,
        owner_id: str = "",
        priority: int = 3,
        difficulty: int = 3,
        project: str = "",
        source: str = "manual",
        description: str = "",
        acceptance: str = "",
        depends_on: list[str] | None = None,
        due_at: str | None = None,
    ) -> dict[str, Any]:
        if owner_type not in OWNER_TYPES:
            raise ValueError(f"owner_type must be one of {sorted(OWNER_TYPES)}")
        depends = [dep.strip() for dep in (depends_on or []) if dep.strip()]
        now = _utc_now()
        task = {
            "id": f"task-{uuid.uuid4().hex[:10]}",
            "title": title.strip(),
            "description": description.strip(),
            "ownerType": owner_type,
            "ownerId": owner_id.strip(),
            "priority": int(priority),
            "difficulty": int(difficulty),
            "status": "todo",
            "project": project.strip(),
            "source": source.strip() or "manual",
            "acceptance": acceptance.strip(),
            "dependsOn": depends,
            "dueAt": due_at,
            "createdAt": now,
            "updatedAt": now,
            "startedAt": None,
            "finishedAt": None,
            "lastResult": "",
            "lastError": "",
            "lastNotifiedAt": None,
        }

        with self._io_lock():
            data = self._read_unlocked()
            data.setdefault("tasks", []).append(task)
            self._write_unlocked(data)
        self.render_board()
        return task

    def update_task(self, task_id: str, **updates: Any) -> dict[str, Any] | None:
        updated_task: dict[str, Any] | None = None
        with self._io_lock():
            data = self._read_unlocked()
            for task in data.get("tasks", []):
                if task.get("id") != task_id:
                    continue
                if "status" in updates and updates["status"]:
                    status = str(updates["status"])
                    if status not in TASK_STATUSES:
                        raise ValueError(f"status must be one of {sorted(TASK_STATUSES)}")
                    task["status"] = status
                    if status == "in_progress" and not task.get("startedAt"):
                        task["startedAt"] = _utc_now()
                    if status in {"done", "failed"}:
                        task["finishedAt"] = _utc_now()
                for key, value in updates.items():
                    if key == "status" or value is None:
                        continue
                    task[key] = value
                task["updatedAt"] = _utc_now()
                self._write_unlocked(data)
                updated_task = dict(task)
                break
        if updated_task:
            self.render_board()
        return updated_task

    def claim_runnable_bot_tasks(self, limit: int = 1) -> list[dict[str, Any]]:
        claimed: list[dict[str, Any]] = []
        with self._io_lock():
            data = self._read_unlocked()
            tasks = data.get("tasks", [])
            by_id = {task.get("id"): task for task in tasks}
            for task in tasks:
                if len(claimed) >= limit:
                    break
                if task.get("ownerType") != "bot" or task.get("status") != "todo":
                    continue
                if not self._deps_satisfied(task, by_id):
                    continue
                task["status"] = "in_progress"
                task["startedAt"] = task.get("startedAt") or _utc_now()
                task["updatedAt"] = _utc_now()
                claimed.append(dict(task))
            if claimed:
                self._write_unlocked(data)
        if claimed:
            self.render_board()
        return claimed

    def complete_task(
        self,
        task_id: str,
        *,
        status: str,
        summary: str,
        raw_result: str = "",
        error: str = "",
    ) -> dict[str, Any] | None:
        if status not in TASK_STATUSES:
            raise ValueError(f"status must be one of {sorted(TASK_STATUSES)}")
        updated = self.update_task(
            task_id,
            status=status,
            lastResult=summary.strip()[:4000],
            rawResult=raw_result[:12000],
            lastError=error.strip()[:1200],
        )
        return updated

    def pending_human_tasks(
        self,
        *,
        limit: int = 3,
        min_renotify_s: int = 4 * 3600,
    ) -> list[dict[str, Any]]:
        now = datetime.now(timezone.utc)
        result: list[dict[str, Any]] = []
        tasks = self.load().get("tasks", [])
        by_id = {task.get("id"): task for task in tasks}
        for task in tasks:
            if len(result) >= limit:
                break
            if task.get("ownerType") != "human" or task.get("status") != "todo":
                continue
            if not self._deps_satisfied(task, by_id):
                continue
            last_notified = task.get("lastNotifiedAt")
            if last_notified:
                try:
                    dt = datetime.fromisoformat(last_notified.replace("Z", "+00:00"))
                    if (now - dt).total_seconds() < min_renotify_s:
                        continue
                except ValueError:
                    pass
            result.append(task)
        return sorted(result, key=lambda t: (t.get("priority", 99), t.get("createdAt", "")))

    def mark_notified(self, task_id: str) -> None:
        self.update_task(task_id, lastNotifiedAt=_utc_now())

    def render_board(self, date_str: str | None = None) -> Path:
        date_key = date_str or _today_str()
        tasks = self.load().get("tasks", [])
        sections = {
            "Todo": [t for t in tasks if t.get("status") == "todo"],
            "In Progress": [t for t in tasks if t.get("status") == "in_progress"],
            "Blocked": [t for t in tasks if t.get("status") == "blocked"],
            "Done": [t for t in tasks if t.get("status") == "done"],
            "Failed": [t for t in tasks if t.get("status") == "failed"],
        }
        lines = [
            f"# Task Board {date_key}",
            "",
            f"- UpdatedAt: {_utc_now()}",
            f"- Total: {len(tasks)}",
            "",
        ]
        for title, rows in sections.items():
            lines.append(f"## {title} ({len(rows)})")
            if not rows:
                lines.append("- (empty)")
                lines.append("")
                continue
            for task in sorted(rows, key=lambda t: (t.get("priority", 99), t.get("createdAt", ""))):
                owner = task.get("ownerType", "unknown")
                priority = task.get("priority", 3)
                project = task.get("project", "-") or "-"
                lines.append(
                    f"- [{task.get('id')}] {task.get('title')} "
                    f"(owner={owner}, p={priority}, project={project})"
                )
            lines.append("")

        board_path = self.boards_dir / f"{date_key}.md"
        board_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        return board_path

    def _deps_satisfied(self, task: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> bool:
        for dep in task.get("dependsOn", []) or []:
            dep_task = by_id.get(dep)
            if not dep_task:
                return False
            if dep_task.get("status") != "done":
                return False
        return True

    @contextmanager
    def _io_lock(self):
        with self._lock:
            self.taskops_dir.mkdir(parents=True, exist_ok=True)
            self.lock_path.touch(exist_ok=True)
            with self.lock_path.open("a+", encoding="utf-8") as lock_file:
                try:
                    import fcntl

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                except Exception:
                    pass
                try:
                    yield
                finally:
                    try:
                        import fcntl

                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                    except Exception:
                        pass

    def _read_unlocked(self) -> dict[str, Any]:
        raw = self.tasks_path.read_text(encoding="utf-8")
        return json.loads(raw)

    def _write_unlocked(self, data: dict[str, Any]) -> None:
        data["updatedAt"] = _utc_now()
        temp_path = self.tasks_path.with_suffix(".json.tmp")
        temp_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        temp_path.replace(self.tasks_path)

    def _validate(self, data: dict[str, Any]) -> None:
        if not isinstance(data, dict):
            raise ValueError("task hub must be a JSON object")
        tasks = data.get("tasks")
        if not isinstance(tasks, list):
            raise ValueError("tasks must be a list")
        for i, task in enumerate(tasks):
            if not isinstance(task, dict):
                raise ValueError(f"tasks[{i}] must be object")
            if not str(task.get("id", "")).strip():
                raise ValueError(f"tasks[{i}].id is required")
            if not str(task.get("title", "")).strip():
                raise ValueError(f"tasks[{i}].title is required")
            status = str(task.get("status", "todo"))
            if status not in TASK_STATUSES:
                raise ValueError(f"tasks[{i}].status invalid")
            owner_type = str(task.get("ownerType", ""))
            if owner_type not in OWNER_TYPES:
                raise ValueError(f"tasks[{i}].ownerType invalid")


def _default_tasks() -> dict[str, Any]:
    return {
        "version": 1,
        "updatedAt": _utc_now(),
        "tasks": [],
    }


def _default_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "B-nanobot TaskOps",
        "type": "object",
        "required": ["version", "updatedAt", "tasks"],
        "properties": {
            "version": {"type": "integer", "minimum": 1},
            "updatedAt": {"type": "string"},
            "tasks": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["id", "title", "ownerType", "status"],
                    "properties": {
                        "id": {"type": "string"},
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "ownerType": {"type": "string", "enum": ["human", "bot"]},
                        "ownerId": {"type": "string"},
                        "priority": {"type": "integer"},
                        "difficulty": {"type": "integer"},
                        "status": {
                            "type": "string",
                            "enum": ["todo", "in_progress", "blocked", "done", "failed"],
                        },
                        "project": {"type": "string"},
                        "source": {"type": "string"},
                        "acceptance": {"type": "string"},
                        "dependsOn": {"type": "array", "items": {"type": "string"}},
                        "dueAt": {"type": ["string", "null"]},
                    },
                },
            },
        },
    }
