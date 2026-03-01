"""B-nanobot Bridge registry loader and formatter."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class BridgeSnapshot:
    """Runtime-friendly view of Bridge registry."""

    project_count: int
    daily_focus: str
    running_projects: list[str]
    projects: list[dict[str, Any]]


class Registry:
    """Load and maintain B-nanobot Bridge project registry files."""

    def __init__(self, registry_dir: Path):
        self.registry_dir = registry_dir
        self.schema_path = registry_dir / "projects.schema.json"
        self.projects_path = registry_dir / "projects.json"

    @classmethod
    def discover(cls, repo_root: Path) -> "Registry":
        """Create registry instance from env or repo default path."""
        env_dir = os.getenv("B_NANOBOT_BRIDGE_REGISTRY_DIR")
        if env_dir:
            return cls(Path(env_dir).expanduser())

        env_bridge_dir = os.getenv("B_NANOBOT_BRIDGE_DIR")
        if env_bridge_dir:
            return cls(Path(env_bridge_dir).expanduser() / "registry")

        return cls(repo_root / "b-nanobot-bridge" / "registry")

    def ensure_files(self) -> None:
        """Ensure registry directory and required files exist."""
        self.registry_dir.mkdir(parents=True, exist_ok=True)

        if not self.schema_path.exists():
            self.schema_path.write_text(
                json.dumps(_default_schema(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

        if not self.projects_path.exists():
            self.projects_path.write_text(
                json.dumps(_default_projects(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    def load(self) -> dict[str, Any]:
        """Load and validate registry JSON."""
        self.ensure_files()
        data = json.loads(self.projects_path.read_text(encoding="utf-8"))
        self._validate(data)
        return data

    def snapshot(self) -> BridgeSnapshot:
        """Build a compact runtime snapshot."""
        data = self.load()
        projects = data.get("projects", [])
        running = [
            p.get("name", p.get("id", "")) for p in projects if p.get("status") == "running"
        ]
        return BridgeSnapshot(
            project_count=len(projects),
            daily_focus=data.get("dailyFocus", "未设置"),
            running_projects=running,
            projects=projects,
        )

    def startup_message(self, snapshot: BridgeSnapshot | None = None) -> str:
        """Human-readable startup summary."""
        snap = snapshot or self.snapshot()
        return f"当前已加载 {snap.project_count} 个项目，今日重点是 {snap.daily_focus}。"

    def prompt_context(self, snapshot: BridgeSnapshot | None = None) -> str:
        """Build context text injected into agent system prompt."""
        snap = snapshot or self.snapshot()
        lines = [
            "## Bridge Registry",
            f"- Projects loaded: {snap.project_count}",
            f"- Daily focus: {snap.daily_focus}",
        ]

        if snap.running_projects:
            running_names = ", ".join(snap.running_projects)
            lines.append("- Running: " + running_names)

        if snap.projects:
            lines.append("- Project states:")
            for project in snap.projects:
                name = project.get("name", project.get("id", "unknown"))
                status = project.get("status", "unknown")
                heartbeat = project.get("lastHeartbeat") or "n/a"
                lines.append(f"  - {name}: status={status}, lastHeartbeat={heartbeat}")

        lines.append(
            "- Treat this registry as operational ground truth for project priority and status."
        )
        return "\n".join(lines)

    def _validate(self, data: dict[str, Any]) -> None:
        """Lightweight schema validation without extra dependencies."""
        if not isinstance(data, dict):
            raise ValueError("projects.json must be a JSON object")

        projects = data.get("projects")
        if not isinstance(projects, list):
            raise ValueError("projects must be a list")

        for idx, project in enumerate(projects):
            if not isinstance(project, dict):
                raise ValueError(f"projects[{idx}] must be an object")
            for field in ("id", "name", "status"):
                if not project.get(field):
                    raise ValueError(f"projects[{idx}].{field} is required")


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _default_projects() -> dict[str, Any]:
    now = _utc_now()
    return {
        "version": 1,
        "updatedAt": now,
        "dailyFocus": "Arb 套利",
        "projects": [
            {
                "id": "arb",
                "name": "Arb 套利",
                "type": "trading",
                "status": "running",
                "lastHeartbeat": now,
                "summary": "Polymarket 套利执行器",
                "meta": {"lastProfitUsd": 5.0},
            },
            {
                "id": "scout",
                "name": "Scout 侦察",
                "type": "edge",
                "status": "running",
                "lastHeartbeat": now,
                "summary": "边缘节点监控与市场情报收集",
                "meta": {"node": "edge-node-1"},
            },
            {
                "id": "wellness-tree",
                "name": "Wellness Tree",
                "type": "app",
                "status": "planning",
                "lastHeartbeat": None,
                "summary": "健康与陪伴应用",
                "meta": {},
            },
        ],
    }


def _default_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "B-nanobot Bridge Projects Registry",
        "type": "object",
        "required": ["version", "updatedAt", "dailyFocus", "projects"],
        "properties": {
            "version": {"type": "integer", "minimum": 1},
            "updatedAt": {"type": "string"},
            "dailyFocus": {"type": "string"},
            "projects": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["id", "name", "status"],
                    "properties": {
                        "id": {"type": "string"},
                        "name": {"type": "string"},
                        "type": {"type": "string"},
                        "status": {
                            "type": "string",
                            "enum": ["running", "paused", "planning", "error", "offline"],
                        },
                        "lastHeartbeat": {"type": ["string", "null"]},
                        "summary": {"type": "string"},
                        "meta": {"type": "object"},
                    },
                },
            },
        },
    }
