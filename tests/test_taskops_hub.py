import tempfile
import unittest
from pathlib import Path

from nanobot.taskops.hub import TaskHub


class TaskHubTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.taskops_dir = Path(self._tmp.name) / "b-nanobot-bridge" / "taskops"
        self.hub = TaskHub(self.taskops_dir)
        self.hub.ensure_files()

    def test_add_task_updates_counts_and_generates_board(self) -> None:
        self.hub.add_task(
            title="bot task",
            owner_type="bot",
            owner_id="nanobot",
            priority=1,
            project="arb",
            description="run checks",
        )
        self.hub.add_task(
            title="human task",
            owner_type="human",
            owner_id="captain",
            priority=2,
            project="arb",
            acceptance="manual confirm",
        )

        counts = self.hub.counts()
        self.assertEqual(counts["total"], 2)
        self.assertEqual(counts["todo"], 2)

        board_path = self.hub.render_board()
        self.assertTrue(board_path.exists())
        board = board_path.read_text(encoding="utf-8")
        self.assertIn("## Todo", board)
        self.assertIn("## In Progress", board)
        self.assertIn("## Blocked", board)
        self.assertIn("## Done", board)

    def test_claim_respects_dependencies(self) -> None:
        first = self.hub.add_task(
            title="first bot task",
            owner_type="bot",
            owner_id="nanobot",
            priority=1,
            project="arb",
        )
        second = self.hub.add_task(
            title="second bot task",
            owner_type="bot",
            owner_id="nanobot",
            priority=2,
            project="arb",
            depends_on=[first["id"]],
        )

        claimed = self.hub.claim_runnable_bot_tasks(limit=2)
        self.assertEqual([item["id"] for item in claimed], [first["id"]])

        self.hub.complete_task(
            first["id"],
            status="done",
            summary="done",
            raw_result='{"status":"done","summary":"done"}',
        )

        claimed_again = self.hub.claim_runnable_bot_tasks(limit=2)
        self.assertEqual([item["id"] for item in claimed_again], [second["id"]])

    def test_human_pending_tasks_obey_renotify_window(self) -> None:
        task = self.hub.add_task(
            title="human approval",
            owner_type="human",
            owner_id="captain",
            priority=1,
            project="arb",
        )

        first_pending = self.hub.pending_human_tasks(limit=3, min_renotify_s=3600)
        self.assertEqual([item["id"] for item in first_pending], [task["id"]])

        self.hub.mark_notified(task["id"])

        second_pending = self.hub.pending_human_tasks(limit=3, min_renotify_s=3600)
        self.assertEqual(second_pending, [])

        third_pending = self.hub.pending_human_tasks(limit=3, min_renotify_s=0)
        self.assertEqual([item["id"] for item in third_pending], [task["id"]])

