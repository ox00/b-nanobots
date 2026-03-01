import asyncio
import tempfile
import unittest
import os
import json
from pathlib import Path
from typing import Any
from unittest import mock

from nanobot.agent.loop import AgentLoop
from nanobot.agent.tools.base import Tool
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.bus.events import InboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.auth import AuthGate
from nanobot.providers.base import LLMProvider, LLMResponse, ToolCallRequest


class _DummyTool(Tool):
    def __init__(self) -> None:
        self.called = False

    @property
    def name(self) -> str:
        return "dummy"

    @property
    def description(self) -> str:
        return "dummy"

    @property
    def parameters(self) -> dict[str, Any]:
        return {"type": "object", "properties": {}, "required": []}

    async def execute(self, **kwargs: Any) -> str:
        self.called = True
        return "ok"


class _FakeProvider(LLMProvider):
    def __init__(self) -> None:
        super().__init__(api_key=None, api_base=None)
        self.chat_calls = 0

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> LLMResponse:
        self.chat_calls += 1
        return LLMResponse(content="stub")

    def get_default_model(self) -> str:
        return "stub-model"


class _ToolCallProvider(LLMProvider):
    def __init__(self) -> None:
        super().__init__(api_key=None, api_base=None)
        self.chat_calls = 0

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> LLMResponse:
        self.chat_calls += 1
        if self.chat_calls == 1:
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="tc-auth-1",
                        name="exec",
                        arguments={"command": "echo blocked"},
                    )
                ],
            )
        return LLMResponse(content="T06_AUTH_TEST_1")

    def get_default_model(self) -> str:
        return "stub-model"


class _NoToolProvider(LLMProvider):
    def __init__(self, content: str = "hi operator") -> None:
        super().__init__(api_key=None, api_base=None)
        self.content = content
        self.chat_calls = 0

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
    ) -> LLMResponse:
        self.chat_calls += 1
        return LLMResponse(content=self.content)

    def get_default_model(self) -> str:
        return "stub-model"


class AuthGateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addAsyncCleanup(self._cleanup_tmp)
        auth_dir = Path(self._tmp.name) / "b-nanobot-bridge" / "auth"
        self.gate = AuthGate(
            auth_dir,
            enabled=True,
            high_risk_tools={"exec", "write_file", "edit_file", "message"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
        )
        self.gate.ensure_files()

    async def _cleanup_tmp(self) -> None:
        self._tmp.cleanup()

    async def test_request_approve_consume_one_time(self) -> None:
        ctx = {
            "sessionKey": "telegram:100",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "captain",
        }
        params = {"command": "echo hello"}

        first = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(first.allowed)
        self.assertTrue(first.request_id.startswith("auth-"))

        pending = self.gate.list_requests(status="pending")
        self.assertEqual(len(pending), 1)
        request_id = pending[0]["id"]

        approved = self.gate.approve(request_id, approver="tester")
        self.assertIsNotNone(approved)
        self.assertEqual(approved["status"], "approved")

        second = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertTrue(second.allowed)

        third = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(third.allowed)
        self.assertNotEqual(third.request_id, request_id)

    async def test_non_risky_tool_is_allowed(self) -> None:
        decision = await self.gate.authorize_or_request(
            "read_file",
            {"path": "/tmp/demo"},
            context={"sessionKey": "telegram:100"},
        )
        self.assertTrue(decision.allowed)

    async def test_reject_flow(self) -> None:
        ctx = {"sessionKey": "telegram:200", "channel": "telegram", "chatId": "200"}
        params = {"path": "/tmp/test.txt", "content": "hello"}
        first = await self.gate.authorize_or_request("write_file", params, context=ctx)
        self.assertFalse(first.allowed)

        rejected = self.gate.reject(first.request_id, approver="tester", reason="unsafe")
        self.assertIsNotNone(rejected)
        self.assertEqual(rejected["status"], "rejected")

        second = await self.gate.authorize_or_request("write_file", params, context=ctx)
        self.assertFalse(second.allowed)
        self.assertNotEqual(second.request_id, first.request_id)

    async def test_tool_registry_hook_blocks_execution(self) -> None:
        registry = ToolRegistry()
        dummy = _DummyTool()
        registry.register(dummy)

        async def hook(name: str, params: dict[str, Any], context: dict[str, Any]) -> str | None:
            if name == "dummy":
                return "AUTH_REQUIRED"
            return None

        registry.set_before_execute_hook(hook)
        result = await registry.execute("dummy", {}, context={"sessionKey": "cli:1"})
        self.assertEqual(result, "AUTH_REQUIRED")
        self.assertFalse(dummy.called)

    async def test_notify_callback_on_new_request(self) -> None:
        sent = []

        async def notify(msg):
            sent.append(msg)

        gate = AuthGate(
            Path(self._tmp.name) / "b-nanobot-bridge" / "auth-notify",
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
            notify_enabled=True,
            notify_channel="telegram",
            notify_to="999",
            notify_callback=notify,
        )
        gate.ensure_files()

        decision = await gate.authorize_or_request(
            "exec",
            {"command": "echo hi"},
            context={"sessionKey": "telegram:999", "channel": "telegram", "chatId": "999"},
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0].channel, "telegram")
        self.assertEqual(sent[0].chat_id, "999")

    async def test_telegram_approve_command_without_llm(self) -> None:
        ctx = {
            "sessionKey": "telegram:100",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "captain",
        }
        decision = await self.gate.authorize_or_request("exec", {"command": "echo t06"}, context=ctx)
        self.assertFalse(decision.allowed)
        request_id = decision.request_id

        provider = _FakeProvider()
        bus = MessageBus()
        workspace = Path(self._tmp.name) / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        fake_home = Path(self._tmp.name) / "fake-home"
        fake_home.mkdir(parents=True, exist_ok=True)

        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            loop = AgentLoop(
                bus=bus,
                provider=provider,
                workspace=workspace,
                model="stub-model",
                auth_gate=self.gate,
            )

            msg = InboundMessage(
                channel="telegram",
                sender_id="1000000000",
                chat_id="100",
                content=f"/approve {request_id}",
            )
            response = await loop._process_message(msg)
        self.assertIsNotNone(response)
        assert response is not None
        self.assertIn("Approved", response.content)
        self.assertEqual(provider.chat_calls, 0)

        approved = self.gate.list_requests(status="approved")
        self.assertEqual(len(approved), 1)
        self.assertEqual(approved[0]["id"], request_id)

    async def test_auth_block_returns_immediately_without_model_fabrication(self) -> None:
        provider = _ToolCallProvider()
        bus = MessageBus()
        workspace = Path(self._tmp.name) / "workspace-hard-stop"
        workspace.mkdir(parents=True, exist_ok=True)
        fake_home = Path(self._tmp.name) / "fake-home-hard-stop"
        fake_home.mkdir(parents=True, exist_ok=True)

        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            loop = AgentLoop(
                bus=bus,
                provider=provider,
                workspace=workspace,
                model="stub-model",
                auth_gate=self.gate,
            )
            msg = InboundMessage(
                channel="telegram",
                sender_id="1000000000",
                chat_id="100",
                content="run blocked command",
            )
            response = await loop._process_message(msg)

        self.assertIsNotNone(response)
        assert response is not None
        self.assertTrue(response.content.startswith("AUTH_REQUIRED:"))
        self.assertEqual(provider.chat_calls, 1)

    async def test_balanced_mode_allows_safe_exec_without_approval(self) -> None:
        gate = AuthGate(
            Path(self._tmp.name) / "b-nanobot-bridge" / "auth-balanced-safe",
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="balanced",
            exec_safe_prefixes=["echo", "ping -c", "git status"],
            exec_deny_patterns=[r"(^|\s)rm(\s|$)"],
        )
        gate.ensure_files()
        decision = await gate.authorize_or_request(
            "exec",
            {"command": "echo t06-balanced"},
            context={"sessionKey": "telegram:100"},
        )
        self.assertTrue(decision.allowed)

    async def test_balanced_mode_blocks_dangerous_or_chained_exec(self) -> None:
        gate = AuthGate(
            Path(self._tmp.name) / "b-nanobot-bridge" / "auth-balanced-deny",
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="balanced",
            exec_safe_prefixes=["echo"],
            exec_deny_patterns=[r"(^|\s)rm(\s|$)"],
        )
        gate.ensure_files()
        deny1 = await gate.authorize_or_request(
            "exec",
            {"command": "rm -rf /tmp/demo"},
            context={"sessionKey": "telegram:100"},
        )
        self.assertFalse(deny1.allowed)

        deny2 = await gate.authorize_or_request(
            "exec",
            {"command": "echo hi && whoami"},
            context={"sessionKey": "telegram:100"},
        )
        self.assertFalse(deny2.allowed)

    async def test_scope_session_reuses_approval_in_same_session(self) -> None:
        ctx = {
            "sessionKey": "telegram:scope",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "1000000000|captain",
        }
        params = {"command": "echo scope-session"}
        first = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(first.allowed)
        row = self.gate.approve(first.request_id, approver="tester", scope="session")
        self.assertIsNotNone(row)
        allowed1 = await self.gate.authorize_or_request("exec", params, context=ctx)
        allowed2 = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertTrue(allowed1.allowed)
        self.assertTrue(allowed2.allowed)

    async def test_scope_ttl_expires_then_requires_approval_again(self) -> None:
        gate = AuthGate(
            Path(self._tmp.name) / "b-nanobot-bridge" / "auth-ttl",
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
        )
        gate.ensure_files()
        ctx = {
            "sessionKey": "telegram:ttl",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "1000000000|captain",
        }
        params = {"command": "echo scope-ttl"}
        first = await gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(first.allowed)
        row = gate.approve(first.request_id, approver="tester", scope="ttl", ttl="1s")
        self.assertIsNotNone(row)
        allowed = await gate.authorize_or_request("exec", params, context=ctx)
        self.assertTrue(allowed.allowed)
        await asyncio.sleep(1.1)
        blocked_again = await gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(blocked_again.allowed)

    async def test_scope_always_matches_principal_across_sessions(self) -> None:
        params = {"command": "echo scope-always"}
        ctx_1 = {
            "sessionKey": "telegram:room1",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "1000000000|captain",
        }
        first = await self.gate.authorize_or_request("exec", params, context=ctx_1)
        self.assertFalse(first.allowed)
        row = self.gate.approve(first.request_id, approver="tester", scope="always")
        self.assertIsNotNone(row)
        ctx_2 = {
            "sessionKey": "telegram:room2",
            "channel": "telegram",
            "chatId": "101",
            "senderId": "1000000000|captain",
        }
        allowed = await self.gate.authorize_or_request("exec", params, context=ctx_2)
        self.assertTrue(allowed.allowed)

    async def test_pending_request_refreshes_expiry_when_repeated(self) -> None:
        ctx = {
            "sessionKey": "telegram:refresh",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "1000000000|captain",
        }
        params = {"command": "echo refresh"}
        first = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(first.allowed)
        rows = self.gate.list_requests(status="pending", limit=5)
        self.assertEqual(len(rows), 1)
        old_expires = rows[0]["expiresAt"]
        await asyncio.sleep(1.1)
        second = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(second.allowed)
        rows2 = self.gate.list_requests(status="pending", limit=5)
        self.assertEqual(len(rows2), 1)
        self.assertEqual(rows2[0]["id"], first.request_id)
        self.assertNotEqual(rows2[0]["expiresAt"], old_expires)

    async def test_take_resume_payload_only_once(self) -> None:
        gate = AuthGate(
            Path(self._tmp.name) / "b-nanobot-bridge" / "auth-resume",
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
            resume_enabled=True,
        )
        gate.ensure_files()
        params = {"command": "echo resume"}
        ctx = {
            "sessionKey": "telegram:100",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "1000000000|captain",
            "resumePayload": {
                "sessionKey": "telegram:100",
                "channel": "telegram",
                "chatId": "100",
                "senderId": "1000000000|captain",
                "content": "echo resume",
            },
        }
        first = await gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(first.allowed)
        gate.approve(first.request_id, approver="tester")
        resume_1 = gate.take_resume_payload(first.request_id)
        resume_2 = gate.take_resume_payload(first.request_id)
        self.assertIsNotNone(resume_1)
        self.assertIsNone(resume_2)

    async def test_revoke_adds_deny_cache_and_forces_reapproval(self) -> None:
        ctx = {
            "sessionKey": "telegram:deny-cache",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "1000000000|captain",
        }
        params = {"command": "echo deny-cache"}
        first = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(first.allowed)
        self.gate.approve(first.request_id, approver="tester", scope="session")
        rules = self.gate.list_rules(status="active")
        self.assertEqual(len(rules), 1)
        rule_id = rules[0]["id"]

        revoked = self.gate.revoke_rule(rule_id, revoked_by="tester")
        self.assertIsNotNone(revoked)
        assert revoked is not None
        self.assertEqual(revoked["status"], "revoked")

        payload = json.loads(self.gate.pending_path.read_text(encoding="utf-8"))
        deny_cache = payload.get("denyCache", [])
        self.assertTrue(deny_cache)
        self.assertEqual(deny_cache[-1]["sourceRuleId"], rule_id)

        second = await self.gate.authorize_or_request("exec", params, context=ctx)
        self.assertFalse(second.allowed)

        audit = self.gate.audit_path.read_text(encoding="utf-8")
        self.assertIn("deny_cache_added", audit)
        self.assertIn("deny_cache_hit", audit)

    def test_approver_acl_matching(self) -> None:
        gate = AuthGate(
            Path(self._tmp.name) / "b-nanobot-bridge" / "auth-acl",
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
            approvers_enabled=True,
            approvers_allow_from=["telegram:1000000000", "1000000000"],
        )
        gate.ensure_files()
        self.assertTrue(
            gate.is_approver_allowed(
                "telegram:1000000000|captain",
                aliases=["1000000000|captain", "telegram:1000000000"],
            )
        )
        self.assertFalse(gate.is_approver_allowed("telegram:111111|guest", aliases=["111111|guest"]))

    async def test_telegram_approve_with_scope_keeps_provider_unused(self) -> None:
        gate = AuthGate(
            Path(self._tmp.name) / "b-nanobot-bridge" / "auth-approve-scope",
            enabled=True,
            high_risk_tools={"exec"},
            approval_ttl_s=600,
            exec_policy_mode="strict",
            approvers_enabled=True,
            approvers_allow_from=["telegram:1000000000"],
        )
        gate.ensure_files()
        ctx = {
            "sessionKey": "telegram:100",
            "channel": "telegram",
            "chatId": "100",
            "senderId": "1000000000|captain",
        }
        decision = await gate.authorize_or_request("exec", {"command": "echo t06"}, context=ctx)
        self.assertFalse(decision.allowed)
        request_id = decision.request_id

        provider = _FakeProvider()
        bus = MessageBus()
        workspace = Path(self._tmp.name) / "workspace-auth-scope"
        workspace.mkdir(parents=True, exist_ok=True)
        fake_home = Path(self._tmp.name) / "fake-home-auth-scope"
        fake_home.mkdir(parents=True, exist_ok=True)

        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            loop = AgentLoop(
                bus=bus,
                provider=provider,
                workspace=workspace,
                model="stub-model",
                auth_gate=gate,
            )
            msg = InboundMessage(
                channel="telegram",
                sender_id="1000000000|captain",
                chat_id="100",
                content=f"/approve {request_id} session",
            )
            response = await loop._process_message(msg)

        self.assertIsNotNone(response)
        assert response is not None
        self.assertIn("Approved", response.content)
        self.assertEqual(provider.chat_calls, 0)
        approved = gate.get_request(request_id)
        self.assertIsNotNone(approved)
        assert approved is not None
        self.assertEqual(approved.get("approvalScope"), "session")

    async def test_command_like_input_without_exec_tool_is_refused(self) -> None:
        provider = _NoToolProvider(content="hi operator")
        bus = MessageBus()
        workspace = Path(self._tmp.name) / "workspace-command-hard"
        workspace.mkdir(parents=True, exist_ok=True)
        fake_home = Path(self._tmp.name) / "fake-home-command-hard"
        fake_home.mkdir(parents=True, exist_ok=True)

        with mock.patch.dict(os.environ, {"HOME": str(fake_home)}):
            loop = AgentLoop(
                bus=bus,
                provider=provider,
                workspace=workspace,
                model="stub-model",
                auth_gate=self.gate,
            )
            msg = InboundMessage(
                channel="telegram",
                sender_id="1000000000",
                chat_id="100",
                content="echo hi && whoami",
            )
            response = await loop._process_message(msg)
        self.assertIsNotNone(response)
        assert response is not None
        self.assertIn("COMMAND_EXEC_REQUIRED:", response.content)

    async def test_discover_uses_policy_json_overrides(self) -> None:
        repo_root = Path(self._tmp.name) / "repo"
        auth_dir = repo_root / "b-nanobot-bridge" / "auth"
        auth_dir.mkdir(parents=True, exist_ok=True)
        (auth_dir / "policy.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "highRiskTools": ["exec"],
                    "execPolicy": {
                        "mode": "off",
                        "safePrefixes": ["echo"],
                        "denyPatterns": [r"(^|\\s)rm(\\s|$)"],
                    },
                    "approvers": {
                        "enabled": True,
                        "allowFrom": ["telegram:1000000000"],
                    },
                    "resume": {
                        "enabled": False,
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

        gate = AuthGate.discover(
            repo_root,
            enabled=True,
            high_risk_tools=["exec", "write_file"],
            approval_ttl_s=600,
            exec_policy_mode="strict",
            exec_safe_prefixes=["ping -c"],
            exec_deny_patterns=[r"(^|\\s)sudo(\\s|$)"],
            notify_enabled=False,
            notify_channel="telegram",
            notify_to="",
            approvers_enabled=False,
            approvers_allow_from=[],
            resume_enabled=True,
            revoke_deny_ttl_s=120,
        )
        self.assertEqual(gate.exec_policy_mode, "off")
        self.assertEqual(gate.high_risk_tools, {"exec"})
        self.assertEqual(gate.exec_safe_prefixes, ["echo"])
        self.assertTrue(gate.approvers_enabled)
        self.assertEqual(gate.approvers_allow_from, {"telegram:1000000000"})
        self.assertFalse(gate.resume_enabled)

        allowed = await gate.authorize_or_request(
            "exec",
            {"command": "rm -rf /tmp/any"},
            context={"sessionKey": "telegram:100"},
        )
        self.assertTrue(allowed.allowed)
