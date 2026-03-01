import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from nanobot.b_nanobot_bridge.toolchain import ToolchainRegistry
from nanobot.taskops.hub import TaskHub
from nanobot.auth import AuthGate


class CliSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo_root = Path(__file__).resolve().parents[1]

        self.toolchain_dir = Path(self._tmp.name) / "b-nanobot-bridge" / "toolchain"
        toolchain = ToolchainRegistry(self.toolchain_dir)
        toolchain.ensure_files()
        toolchain.save(
            {
                "version": 1,
                "updatedAt": "2026-02-19T00:00:00Z",
                "tools": [
                    {
                        "id": "local-python",
                        "name": "Local Python",
                        "category": "dev",
                        "enabled": True,
                        "healthCheck": f'{sys.executable} -c "print(123)"',
                    },
                    {
                        "id": "disabled",
                        "name": "Disabled Tool",
                        "category": "dev",
                        "enabled": False,
                        "healthCheck": "",
                    },
                ],
            }
        )

        self.taskops_dir = Path(self._tmp.name) / "b-nanobot-bridge" / "taskops"
        hub = TaskHub(self.taskops_dir)
        hub.ensure_files()
        hub.add_task(
            title="smoke task",
            owner_type="bot",
            owner_id="nanobot",
            project="arb",
            description="cli smoke",
        )
        self.auth_dir = Path(self._tmp.name) / "b-nanobot-bridge" / "auth"

    def _run_cli(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["B_NANOBOT_BRIDGE_TOOLCHAIN_DIR"] = str(self.toolchain_dir)
        env["B_NANOBOT_BRIDGE_TASKOPS_DIR"] = str(self.taskops_dir)
        env["B_NANOBOT_BRIDGE_AUTH_DIR"] = str(self.auth_dir)
        return subprocess.run(
            [sys.executable, "-m", "nanobot.cli.commands", *args],
            cwd=self.repo_root,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_toolchain_status_and_check(self) -> None:
        status = self._run_cli(["toolchain", "status"])
        self.assertEqual(status.returncode, 0, msg=status.stderr)
        self.assertIn("Toolchain Registry", status.stdout)
        self.assertIn("local-python", status.stdout)

        check = self._run_cli(["toolchain", "check", "--tool", "local-python", "--timeout", "3"])
        self.assertEqual(check.returncode, 0, msg=check.stderr)
        self.assertIn("local-python", check.stdout)
        self.assertIn("ok", check.stdout.lower())

        payload = json.loads((self.toolchain_dir / "registry.json").read_text(encoding="utf-8"))
        tool = next(item for item in payload["tools"] if item["id"] == "local-python")
        self.assertIn("lastHealth", tool)

    def test_taskops_list_and_board(self) -> None:
        listed = self._run_cli(["taskops", "list"])
        self.assertEqual(listed.returncode, 0, msg=listed.stderr)
        self.assertIn("TaskOps", listed.stdout)
        self.assertIn("smoke task", listed.stdout)

        board = self._run_cli(["taskops", "board"])
        self.assertEqual(board.returncode, 0, msg=board.stderr)
        self.assertIn("Board generated", board.stdout)

    def test_auth_list_smoke(self) -> None:
        listed = self._run_cli(["auth", "list"])
        self.assertEqual(listed.returncode, 0, msg=listed.stderr)
        self.assertIn("No authorization requests", listed.stdout)

    def test_auth_approve_smoke(self) -> None:
        gate = AuthGate(
            self.auth_dir,
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
        )
        gate.ensure_files()
        # seed one pending request
        import asyncio

        asyncio.run(
            gate.authorize_or_request(
                "exec",
                {"command": "echo hi"},
                context={"sessionKey": "cli:test", "channel": "cli", "chatId": "test"},
            )
        )
        pending = gate.list_requests(status="pending")
        self.assertEqual(len(pending), 1)
        request_id = pending[0]["id"]

        approved = self._run_cli(["auth", "approve", request_id])
        self.assertEqual(approved.returncode, 0, msg=approved.stderr)
        self.assertIn("Approved", approved.stdout)

    def test_auth_rules_and_revoke_smoke(self) -> None:
        gate = AuthGate(
            self.auth_dir,
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
        )
        gate.ensure_files()
        import asyncio

        decision = asyncio.run(
            gate.authorize_or_request(
                "exec",
                {"command": "echo rule"},
                context={"sessionKey": "cli:test", "channel": "cli", "chatId": "test", "senderId": "tester"},
            )
        )
        self.assertFalse(decision.allowed)
        gate.approve(decision.request_id, approver="manual", scope="session")

        listed = self._run_cli(["auth", "rules"])
        self.assertEqual(listed.returncode, 0, msg=listed.stderr)
        self.assertIn("Auth Rules", listed.stdout)
        self.assertIn("rule-", listed.stdout)

        rules = gate.list_rules(status="active")
        self.assertTrue(rules)
        revoked = self._run_cli(["auth", "revoke", rules[0]["id"]])
        self.assertEqual(revoked.returncode, 0, msg=revoked.stderr)
        self.assertIn("Revoked", revoked.stdout)
