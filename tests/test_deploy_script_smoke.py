import subprocess
import unittest
from pathlib import Path


class DeployScriptSmokeTests(unittest.TestCase):
    def test_status_command_reports_runtime_paths(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            ["bash", "deploy/b_nanobot_core_deploy.sh", "status"],
            cwd=repo_root,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("runtime_home", result.stdout)
        self.assertIn("gateway_port", result.stdout)
        self.assertIn("pid_file", result.stdout)

