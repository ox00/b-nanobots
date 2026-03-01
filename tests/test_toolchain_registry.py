import json
import sys
import tempfile
import unittest
from pathlib import Path

from nanobot.b_nanobot_bridge.toolchain import ToolchainRegistry


class ToolchainRegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.toolchain_dir = Path(self._tmp.name) / "b-nanobot-bridge" / "toolchain"
        self.registry = ToolchainRegistry(self.toolchain_dir)
        self.registry.ensure_files()

    def test_snapshot_after_default_bootstrap(self) -> None:
        snapshot = self.registry.snapshot()
        self.assertGreater(snapshot["total"], 0)
        self.assertIn("tools", snapshot)
        self.assertIn("enabled", snapshot)

    def test_save_rejects_invalid_structure(self) -> None:
        with self.assertRaises(ValueError):
            self.registry.save({"version": 1, "updatedAt": "2026-02-19T00:00:00Z", "tools": "bad"})

    def test_health_check_updates_last_health(self) -> None:
        data = {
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
                    "id": "disabled-tool",
                    "name": "Disabled",
                    "category": "dev",
                    "enabled": False,
                    "healthCheck": f'{sys.executable} -c "import sys; sys.exit(1)"',
                },
                {
                    "id": "failing-tool",
                    "name": "Failing",
                    "category": "dev",
                    "enabled": True,
                    "healthCheck": f'{sys.executable} -c "import sys; sys.exit(2)"',
                },
            ],
        }
        self.registry.save(data)

        results = self.registry.run_health_checks(timeout_s=5)
        status_by_id = {item["id"]: item["status"] for item in results}

        self.assertEqual(status_by_id["local-python"], "ok")
        self.assertEqual(status_by_id["disabled-tool"], "skipped")
        self.assertEqual(status_by_id["failing-tool"], "error")

        reloaded = json.loads(self.registry.registry_path.read_text(encoding="utf-8"))
        tools = {item["id"]: item for item in reloaded["tools"]}
        self.assertIn("lastHealth", tools["local-python"])
        self.assertIn("lastHealth", tools["disabled-tool"])
        self.assertIn("lastHealth", tools["failing-tool"])

