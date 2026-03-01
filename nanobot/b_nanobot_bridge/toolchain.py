"""Toolchain registry for capability governance."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ToolchainRegistry:
    """Load and manage toolchain capabilities for b-nanobot."""

    def __init__(self, toolchain_dir: Path):
        self.toolchain_dir = toolchain_dir
        self.registry_path = toolchain_dir / "registry.json"
        self.schema_path = toolchain_dir / "registry.schema.json"

    @classmethod
    def discover(cls, repo_root: Path) -> "ToolchainRegistry":
        env_dir = os.getenv("B_NANOBOT_BRIDGE_TOOLCHAIN_DIR")
        if env_dir:
            return cls(Path(env_dir).expanduser())
        return cls(repo_root / "b-nanobot-bridge" / "toolchain")

    def ensure_files(self) -> None:
        self.toolchain_dir.mkdir(parents=True, exist_ok=True)
        if not self.schema_path.exists():
            self.schema_path.write_text(
                json.dumps(_default_schema(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        if not self.registry_path.exists():
            self.registry_path.write_text(
                json.dumps(_default_registry(), indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )

    def load(self) -> dict[str, Any]:
        self.ensure_files()
        data = json.loads(self.registry_path.read_text(encoding="utf-8"))
        self._validate(data)
        return data

    def save(self, data: dict[str, Any]) -> None:
        self._validate(data)
        data["updatedAt"] = _utc_now()
        self.registry_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def snapshot(self) -> dict[str, Any]:
        data = self.load()
        tools = data.get("tools", [])
        enabled = [tool for tool in tools if tool.get("enabled")]
        categories = sorted({tool.get("category", "other") for tool in tools})
        return {
            "total": len(tools),
            "enabled": len(enabled),
            "categories": categories,
            "tools": tools,
        }

    def run_health_checks(
        self,
        *,
        target_ids: set[str] | None = None,
        timeout_s: int = 8,
    ) -> list[dict[str, Any]]:
        data = self.load()
        results: list[dict[str, Any]] = []

        for tool in data.get("tools", []):
            tool_id = str(tool.get("id", ""))
            if target_ids and tool_id not in target_ids:
                continue

            check_cmd = str(tool.get("healthCheck", "")).strip()
            enabled = bool(tool.get("enabled", False))
            now = _utc_now()

            if not enabled:
                tool["lastHealth"] = {"checkedAt": now, "status": "skipped", "detail": "disabled"}
                results.append(
                    {
                        "id": tool_id,
                        "name": tool.get("name", tool_id),
                        "status": "skipped",
                        "detail": "disabled",
                    }
                )
                continue

            if not check_cmd:
                tool["lastHealth"] = {"checkedAt": now, "status": "unknown", "detail": "no check command"}
                results.append(
                    {
                        "id": tool_id,
                        "name": tool.get("name", tool_id),
                        "status": "unknown",
                        "detail": "no check command",
                    }
                )
                continue

            try:
                completed = subprocess.run(
                    shlex.split(check_cmd),
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                    check=False,
                )
                if completed.returncode == 0:
                    status = "ok"
                    detail = (completed.stdout or "").strip()[:240] or "ok"
                else:
                    status = "error"
                    stderr = (completed.stderr or "").strip()[:240]
                    detail = stderr or f"exit={completed.returncode}"
            except Exception as exc:
                status = "error"
                detail = str(exc)[:240]

            tool["lastHealth"] = {"checkedAt": now, "status": status, "detail": detail}
            results.append(
                {
                    "id": tool_id,
                    "name": tool.get("name", tool_id),
                    "status": status,
                    "detail": detail,
                }
            )

        self.save(data)
        return results

    def _validate(self, data: dict[str, Any]) -> None:
        if not isinstance(data, dict):
            raise ValueError("toolchain registry must be a JSON object")
        tools = data.get("tools")
        if not isinstance(tools, list):
            raise ValueError("toolchain.tools must be a list")
        for i, tool in enumerate(tools):
            if not isinstance(tool, dict):
                raise ValueError(f"tools[{i}] must be an object")
            for field in ("id", "name", "category"):
                if not str(tool.get(field, "")).strip():
                    raise ValueError(f"tools[{i}].{field} is required")
            if not isinstance(tool.get("enabled", False), bool):
                raise ValueError(f"tools[{i}].enabled must be boolean")


def _default_registry() -> dict[str, Any]:
    now = _utc_now()
    return {
        "version": 1,
        "updatedAt": now,
        "tools": [
            {
                "id": "websearch-tavily",
                "name": "WebSearch (Tavily)",
                "category": "network",
                "enabled": False,
                "authRef": "TAVILY_API_KEY",
                "healthCheck": "bash -lc 'test -n \"$TAVILY_API_KEY\"'",
                "riskLevel": "medium",
            },
            {
                "id": "github",
                "name": "GitHub",
                "category": "project",
                "enabled": True,
                "authRef": "GH_TOKEN",
                "healthCheck": "gh --version",
                "riskLevel": "medium",
            },
            {
                "id": "feishu",
                "name": "Feishu",
                "category": "project",
                "enabled": False,
                "authRef": "FEISHU_APP_ID/FEISHU_APP_SECRET",
                "healthCheck": "",
                "riskLevel": "medium",
            },
            {
                "id": "codex",
                "name": "Codex CLI",
                "category": "dev",
                "enabled": True,
                "authRef": "OPENAI_API_KEY",
                "healthCheck": "codex --help",
                "riskLevel": "high",
            },
            {
                "id": "claude-code",
                "name": "Claude Code",
                "category": "dev",
                "enabled": False,
                "authRef": "ANTHROPIC_API_KEY",
                "healthCheck": "claude --help",
                "riskLevel": "high",
            },
            {
                "id": "telegram-bot",
                "name": "Telegram Bot Channel",
                "category": "comm",
                "enabled": True,
                "authRef": "config.channels.telegram.token",
                "healthCheck": "",
                "riskLevel": "low",
            },
        ],
    }


def _default_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "B-nanobot Toolchain Registry",
        "type": "object",
        "required": ["version", "updatedAt", "tools"],
        "properties": {
            "version": {"type": "integer", "minimum": 1},
            "updatedAt": {"type": "string"},
            "tools": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["id", "name", "category", "enabled"],
                    "properties": {
                        "id": {"type": "string"},
                        "name": {"type": "string"},
                        "category": {"type": "string"},
                        "enabled": {"type": "boolean"},
                        "authRef": {"type": "string"},
                        "healthCheck": {"type": "string"},
                        "riskLevel": {"type": "string"},
                        "lastHealth": {
                            "type": "object",
                            "properties": {
                                "checkedAt": {"type": "string"},
                                "status": {"type": "string"},
                                "detail": {"type": "string"},
                            },
                        },
                    },
                },
            },
        },
    }
