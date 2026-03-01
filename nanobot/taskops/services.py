"""Background services for bot dispatch and human notifications."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from loguru import logger

from nanobot.bus.events import OutboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.taskops.hub import TaskHub


class TaskDispatcherService:
    """Auto-dispatch runnable bot tasks from task hub."""

    def __init__(
        self,
        task_hub: TaskHub,
        process_task_callback,
        *,
        interval_s: int = 120,
        max_tasks_per_tick: int = 1,
    ):
        self.task_hub = task_hub
        self.process_task_callback = process_task_callback
        self.interval_s = max(15, int(interval_s))
        self.max_tasks_per_tick = max(1, int(max_tasks_per_tick))
        self._running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("Task dispatcher started")

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        while self._running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Task dispatcher tick failed: {exc}")
            await asyncio.sleep(self.interval_s)

    async def _tick(self) -> None:
        tasks = self.task_hub.claim_runnable_bot_tasks(limit=self.max_tasks_per_tick)
        if not tasks:
            return

        for task in tasks:
            task_id = task.get("id", "")
            try:
                prompt = _build_task_prompt(task)
                response = await self.process_task_callback(prompt, f"taskops:{task_id}")
                status, summary = _parse_task_result(response)
                self.task_hub.complete_task(
                    task_id,
                    status=status,
                    summary=summary,
                    raw_result=response or "",
                )
                logger.info(f"Task dispatcher: {task_id} -> {status}")
            except Exception as exc:
                self.task_hub.complete_task(
                    task_id,
                    status="failed",
                    summary=f"execution failed: {exc}",
                    error=str(exc),
                )
                logger.error(f"Task dispatcher: {task_id} failed: {exc}")

        self.task_hub.render_board()


class HumanTaskNotifierService:
    """Notify human-owned tasks via configured channel."""

    def __init__(
        self,
        task_hub: TaskHub,
        bus: MessageBus,
        *,
        enabled: bool,
        channel: str,
        to: str,
        interval_s: int = 300,
        min_renotify_s: int = 4 * 3600,
        max_tasks_per_tick: int = 3,
    ):
        self.task_hub = task_hub
        self.bus = bus
        self.enabled = enabled and bool(channel.strip()) and bool(to.strip())
        self.channel = channel.strip()
        self.to = to.strip()
        self.interval_s = max(30, int(interval_s))
        self.min_renotify_s = max(300, int(min_renotify_s))
        self.max_tasks_per_tick = max(1, int(max_tasks_per_tick))
        self._running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if not self.enabled:
            logger.info("Human notifier disabled")
            return
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("Human task notifier started")

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        while self._running:
            try:
                await self._tick()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Human notifier tick failed: {exc}")
            await asyncio.sleep(self.interval_s)

    async def _tick(self) -> None:
        tasks = self.task_hub.pending_human_tasks(
            limit=self.max_tasks_per_tick,
            min_renotify_s=self.min_renotify_s,
        )
        if not tasks:
            return

        for task in tasks:
            content = _build_human_message(task)
            await self.bus.publish_outbound(
                OutboundMessage(
                    channel=self.channel,
                    chat_id=self.to,
                    content=content,
                )
            )
            self.task_hub.mark_notified(task.get("id", ""))
            logger.info(f"Human notifier: sent task {task.get('id')}")

        self.task_hub.render_board()


class TaskBoardRefreshService:
    """Periodic daily board refresh to guarantee day-level updates."""

    def __init__(self, task_hub: TaskHub, *, interval_s: int = 3600):
        self.task_hub = task_hub
        self.interval_s = max(60, int(interval_s))
        self._running = False
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop())
        logger.info("Task board refresh started")

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        while self._running:
            try:
                self.task_hub.render_board()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error(f"Task board refresh failed: {exc}")
            await asyncio.sleep(self.interval_s)


def _build_task_prompt(task: dict[str, Any]) -> str:
    payload = {
        "id": task.get("id"),
        "title": task.get("title"),
        "description": task.get("description"),
        "project": task.get("project"),
        "acceptance": task.get("acceptance"),
        "priority": task.get("priority"),
        "difficulty": task.get("difficulty"),
    }
    return (
        "You are running a bot task from B-nanobot TaskOps.\n"
        "Execute the task using available tools. Then respond with JSON only:\n"
        '{"status":"done|blocked|failed","summary":"short summary"}\n'
        f"Task payload:\n{json.dumps(payload, ensure_ascii=False, indent=2)}"
    )


def _parse_task_result(response: str) -> tuple[str, str]:
    text = (response or "").strip()
    if not text:
        return "done", "completed (empty response)"

    match = re.search(r"\{[\s\S]*\}", text)
    if match:
        try:
            data = json.loads(match.group(0))
            status = str(data.get("status", "done")).strip().lower()
            if status not in {"done", "blocked", "failed"}:
                status = "done"
            summary = str(data.get("summary", "")).strip() or text[:280]
            return status, summary[:800]
        except Exception:
            pass
    return "done", text[:800]


def _build_human_message(task: dict[str, Any]) -> str:
    task_id = task.get("id", "-")
    title = task.get("title", "(untitled)")
    description = (task.get("description", "") or "").strip()
    acceptance = (task.get("acceptance", "") or "").strip()
    project = task.get("project", "-") or "-"
    priority = task.get("priority", 3)
    lines = [
        "【B-nanobot TaskOps】需要人工协同任务",
        f"- ID: `{task_id}`",
        f"- 标题: {title}",
        f"- 项目: {project}",
        f"- 优先级: P{priority}",
    ]
    if description:
        lines.append(f"- 描述: {description}")
    if acceptance:
        lines.append(f"- 验收: {acceptance}")
    lines.append("请处理后在任务面板更新状态。")
    return "\n".join(lines)
