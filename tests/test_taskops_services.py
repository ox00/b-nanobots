import asyncio
import tempfile
import unittest
from pathlib import Path

from nanobot.bus.queue import MessageBus
from nanobot.taskops.hub import TaskHub
from nanobot.taskops.services import HumanTaskNotifierService, TaskDispatcherService


class TaskOpsServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addAsyncCleanup(self._cleanup_tmp)
        taskops_dir = Path(self._tmp.name) / "b-nanobot-bridge" / "taskops"
        self.hub = TaskHub(taskops_dir)
        self.hub.ensure_files()

    async def _cleanup_tmp(self) -> None:
        self._tmp.cleanup()

    async def test_dispatcher_completes_claimed_bot_task(self) -> None:
        task = self.hub.add_task(
            title="bot run",
            owner_type="bot",
            owner_id="nanobot",
            project="arb",
            description="do something",
        )

        async def process_task(prompt: str, session_key: str) -> str:
            self.assertIn(task["id"], session_key)
            self.assertIn("bot run", prompt)
            return '{"status":"done","summary":"completed by test"}'

        dispatcher = TaskDispatcherService(
            self.hub,
            process_task,
            interval_s=120,
            max_tasks_per_tick=1,
        )
        await dispatcher._tick()

        updated = self.hub.list_tasks(status="done", owner_type="bot")
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["id"], task["id"])
        self.assertIn("completed by test", updated[0]["lastResult"])

    async def test_notifier_sends_human_task_and_marks_notified(self) -> None:
        task = self.hub.add_task(
            title="manual approval",
            owner_type="human",
            owner_id="captain",
            project="arb",
            description="need owner approval",
        )

        bus = MessageBus()
        notifier = HumanTaskNotifierService(
            self.hub,
            bus,
            enabled=True,
            channel="telegram",
            to="123456",
            interval_s=300,
            min_renotify_s=3600,
            max_tasks_per_tick=3,
        )

        await notifier._tick()
        outbound = await asyncio.wait_for(bus.consume_outbound(), timeout=1)
        self.assertEqual(outbound.channel, "telegram")
        self.assertEqual(outbound.chat_id, "123456")
        self.assertIn(task["id"], outbound.content)

        reloaded = {item["id"]: item for item in self.hub.load()["tasks"]}
        self.assertTrue(reloaded[task["id"]]["lastNotifiedAt"])

        await notifier._tick()
        self.assertEqual(bus.outbound_size, 0)

