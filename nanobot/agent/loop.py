"""Agent loop: the core processing engine."""

import asyncio
import json
import re
import shlex
from pathlib import Path
from typing import Any

from loguru import logger

from nanobot.bus.events import InboundMessage, OutboundMessage
from nanobot.bus.queue import MessageBus
from nanobot.providers.base import LLMProvider
from nanobot.agent.context import ContextBuilder
from nanobot.agent.tools.registry import ToolRegistry
from nanobot.agent.tools.filesystem import ReadFileTool, WriteFileTool, EditFileTool, ListDirTool
from nanobot.agent.tools.shell import ExecTool
from nanobot.agent.tools.web import WebSearchTool, WebFetchTool
from nanobot.agent.tools.message import MessageTool
from nanobot.agent.tools.spawn import SpawnTool
from nanobot.agent.tools.memory_tools import RememberTool, RecallTool, AnchorTool, HeartbeatTool
from nanobot.agent.subagent import SubagentManager
from nanobot.session.manager import SessionManager
from nanobot.utils.helpers import parse_session_key
from nanobot.auth import AuthGate

COMMAND_HEADS = {
    "echo",
    "ls",
    "pwd",
    "whoami",
    "date",
    "uname",
    "id",
    "cat",
    "head",
    "tail",
    "wc",
    "ping",
    "git",
    "python",
    "python3",
    "pip",
    "pip3",
    "curl",
    "wget",
    "rg",
    "grep",
    "find",
    "awk",
    "sed",
    "mkdir",
    "touch",
    "cp",
    "mv",
    "rm",
    "chmod",
    "chown",
    "kill",
}
COMMAND_HEAD_RE = re.compile(r"^(?:sudo\s+)?([a-zA-Z][a-zA-Z0-9_.-]*)(?:\s|$)")


class AgentLoop:
    """
    The agent loop is the core processing engine.
    
    It:
    1. Receives messages from the bus
    2. Builds context with history, memory, skills
    3. Calls the LLM
    4. Executes tool calls
    5. Sends responses back
    """
    
    def __init__(
        self,
        bus: MessageBus,
        provider: LLMProvider,
        workspace: Path,
        model: str | None = None,
        max_iterations: int = 20,
        brave_api_key: str | None = None,
        bridge_context: str = "",
        auth_gate: AuthGate | None = None,
    ):
        self.bus = bus
        self.provider = provider
        self.workspace = workspace
        self.model = model or provider.get_default_model()
        self.max_iterations = max_iterations
        self.brave_api_key = brave_api_key
        self.auth_gate = auth_gate
        
        self.context = ContextBuilder(workspace, bridge_context=bridge_context)
        self.sessions = SessionManager(workspace)
        self.tools = ToolRegistry()
        self.subagents = SubagentManager(
            provider=provider,
            workspace=workspace,
            bus=bus,
            model=self.model,
            brave_api_key=brave_api_key,
            auth_gate=auth_gate,
        )
        
        self._running = False
        self._register_default_tools()
        if self.auth_gate:
            self.tools.set_before_execute_hook(self._auth_guard)
    
    def _register_default_tools(self) -> None:
        """Register the default set of tools."""
        # File tools
        self.tools.register(ReadFileTool())
        self.tools.register(WriteFileTool())
        self.tools.register(EditFileTool())
        self.tools.register(ListDirTool())
        
        # Shell tool
        self.tools.register(ExecTool(working_dir=str(self.workspace)))
        
        # Web tools
        self.tools.register(WebSearchTool(api_key=self.brave_api_key))
        self.tools.register(WebFetchTool())
        
        # Message tool
        message_tool = MessageTool(send_callback=self.bus.publish_outbound)
        self.tools.register(message_tool)
        
        # Spawn tool (for subagents)
        spawn_tool = SpawnTool(manager=self.subagents)
        self.tools.register(spawn_tool)

        # Memory Maze tools
        self.tools.register(RememberTool(self.context.memory))
        self.tools.register(RecallTool(self.context.memory))
        self.tools.register(AnchorTool(self.context.memory))
        self.tools.register(HeartbeatTool(self.context.memory))
    
    async def run(self) -> None:
        """Run the agent loop, processing messages from the bus."""
        self._running = True
        logger.info("Agent loop started")
        
        while self._running:
            try:
                # Wait for next message
                msg = await asyncio.wait_for(
                    self.bus.consume_inbound(),
                    timeout=1.0
                )
                
                # Process it
                try:
                    response = await self._process_message(msg)
                    if response:
                        await self.bus.publish_outbound(response)
                except Exception as e:
                    logger.error(f"Error processing message: {e}")
                    # Send error response
                    await self.bus.publish_outbound(OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content=f"Sorry, I encountered an error: {str(e)}"
                    ))
            except asyncio.TimeoutError:
                continue

    async def _auth_guard(
        self,
        tool_name: str,
        params: dict[str, Any],
        context: dict[str, Any],
    ) -> str | None:
        if not self.auth_gate:
            return None
        decision = await self.auth_gate.authorize_or_request(tool_name, params, context=context)
        return None if decision.allowed else decision.message
    
    def stop(self) -> None:
        """Stop the agent loop."""
        self._running = False
        logger.info("Agent loop stopping")
    
    async def _process_message(self, msg: InboundMessage) -> OutboundMessage | None:
        """
        Process a single inbound message.
        
        Args:
            msg: The inbound message to process.
        
        Returns:
            The response message, or None if no response needed.
        """
        # Handle system messages (subagent announces)
        # The chat_id contains the original "channel:chat_id" to route back to
        if msg.channel == "system":
            return await self._process_system_message(msg)

        auth_cmd_response = await self._handle_auth_command(msg)
        if auth_cmd_response:
            session = self.sessions.get_or_create(msg.session_key)
            session.add_message("user", msg.content)
            session.add_message("assistant", auth_cmd_response.content)
            self.sessions.save(session)
            return auth_cmd_response
        
        logger.info(f"Processing message from {msg.channel}:{msg.sender_id}")
        
        # Get or create session
        session = self.sessions.get_or_create(msg.session_key)
        
        # Update tool contexts
        message_tool = self.tools.get("message")
        if isinstance(message_tool, MessageTool):
            message_tool.set_context(msg.channel, msg.chat_id)
        
        spawn_tool = self.tools.get("spawn")
        if isinstance(spawn_tool, SpawnTool):
            spawn_tool.set_context(msg.channel, msg.chat_id)
        
        # Build initial messages (use get_history for LLM-formatted messages)
        messages = self.context.build_messages(
            history=session.get_history(),
            current_message=msg.content,
            media=msg.media if msg.media else None,
        )
        
        # Agent loop
        iteration = 0
        final_content = None
        blocked_message: str | None = None
        command_like = self._looks_like_shell_command(msg.content)
        exec_tool_called = False
        
        while iteration < self.max_iterations:
            iteration += 1
            
            # Call LLM
            response = await self.provider.chat(
                messages=messages,
                tools=self.tools.get_definitions(),
                model=self.model
            )
            
            # Handle tool calls
            if response.has_tool_calls:
                # Add assistant message with tool calls
                tool_call_dicts = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments)  # Must be JSON string
                        }
                    }
                    for tc in response.tool_calls
                ]
                messages = self.context.add_assistant_message(
                    messages, response.content, tool_call_dicts
                )
                
                # Execute tools
                for tool_call in response.tool_calls:
                    args_str = json.dumps(tool_call.arguments)
                    logger.debug(f"Executing tool: {tool_call.name} with arguments: {args_str}")
                    if tool_call.name == "exec":
                        exec_tool_called = True
                    tool_context = {
                        "sessionKey": msg.session_key,
                        "channel": msg.channel,
                        "chatId": msg.chat_id,
                        "senderId": msg.sender_id,
                        "resumePayload": self._build_resume_payload(msg),
                    }
                    result = await self.tools.execute(
                        tool_call.name,
                        tool_call.arguments,
                        context=tool_context,
                    )
                    if self._is_auth_required_result(result):
                        blocked_message = result
                        break
                    messages = self.context.add_tool_result(
                        messages, tool_call.id, tool_call.name, result
                    )
                if blocked_message:
                    final_content = blocked_message
                    break
            else:
                # No tool calls, we're done
                final_content = response.content
                break
        
        if final_content is None:
            final_content = "I've completed processing but have no response to give."
        elif command_like and not exec_tool_called and not self._is_auth_required_result(final_content):
            final_content = (
                "COMMAND_EXEC_REQUIRED: Command-like input must be executed via `exec` tool. "
                "I won't provide a guessed result without tool execution."
            )
        
        # Save to session
        session.add_message("user", msg.content)
        session.add_message("assistant", final_content)
        self.sessions.save(session)
        
        return OutboundMessage(
            channel=msg.channel,
            chat_id=msg.chat_id,
            content=final_content
        )

    async def _handle_auth_command(self, msg: InboundMessage) -> OutboundMessage | None:
        """Handle inline auth gate commands without invoking the LLM."""
        if not self.auth_gate or not self.auth_gate.enabled:
            return None

        text = (msg.content or "").strip()
        if not text.startswith("/"):
            return None

        try:
            parts = shlex.split(text)
        except ValueError:
            return OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content=(
                    "Auth command parse error. Use: "
                    "/approve <id> [once|session|ttl <duration>|always] | "
                    "/reject <id> [reason] | /auth list"
                ),
            )

        if not parts:
            return None

        action = ""
        args: list[str] = []
        head = parts[0].lower()

        if head == "/auth":
            if len(parts) < 2:
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=(
                        "Usage: /auth list [status] | "
                        "/auth approve <id> [once|session|ttl <duration>|always] | "
                        "/auth reject <id> [reason]"
                    ),
                )
            action = parts[1].lower()
            args = parts[2:]
        elif head in {"/approve", "/reject", "/authlist"}:
            action = head[1:]
            args = parts[1:]
        else:
            return None

        approver = f"{msg.channel}:{msg.sender_id}"
        approver_aliases = self._build_approver_aliases(msg.channel, msg.sender_id)

        def _acl_denied_response(request_id: str = "") -> OutboundMessage:
            self.auth_gate.audit_event(
                event="approver_denied",
                request_id=request_id,
                payload={
                    "entrypoint": "channel",
                    "channel": msg.channel,
                    "chatId": msg.chat_id,
                    "senderId": msg.sender_id,
                    "action": action,
                },
            )
            return OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content="Unauthorized approver. You are not allowed to run auth commands.",
            )

        if action == "list":
            if not self.auth_gate.is_approver_allowed(approver, aliases=approver_aliases):
                return _acl_denied_response()
            status = (args[0].lower() if args else "pending")
            query_status = None if status in {"all", "*"} else status
            rows = self.auth_gate.list_requests(status=query_status, limit=10)
            counts = self.auth_gate.counts()
            if not rows:
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=f"No auth requests. counts={counts}",
                )
            lines = [f"Auth requests ({status}):"]
            for row in rows:
                lines.append(
                    f"- {row.get('id')} | {row.get('status')} | {row.get('tool')} | session={row.get('sessionKey')}"
                )
            lines.append(f"counts={counts}")
            return OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content="\n".join(lines),
            )

        if action == "approve":
            if not args:
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=(
                        "Usage: /approve <request-id> [once|session|ttl <duration>|always] "
                        "(or /auth approve ...)"
                    ),
                )
            request_id = args[0].strip()
            if not self.auth_gate.is_approver_allowed(approver, aliases=approver_aliases):
                return _acl_denied_response(request_id)
            scope = "once"
            ttl = ""
            if len(args) >= 2:
                raw_scope = args[1].strip().lower()
                if raw_scope in {"once", "session", "always"}:
                    scope = raw_scope
                elif raw_scope == "ttl":
                    scope = "ttl"
                    ttl = args[2].strip() if len(args) >= 3 else ""
                    if not ttl:
                        return OutboundMessage(
                            channel=msg.channel,
                            chat_id=msg.chat_id,
                            content="Usage: /approve <request-id> ttl <duration>, e.g. /approve auth-xxxx ttl 15m",
                        )
                else:
                    return OutboundMessage(
                        channel=msg.channel,
                        chat_id=msg.chat_id,
                        content="Unsupported scope. Use: once|session|ttl <duration>|always",
                    )
            try:
                row = self.auth_gate.approve(
                    request_id,
                    approver=approver,
                    scope=scope,
                    ttl=ttl,
                )
            except ValueError as e:
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=str(e),
                )
            if not row:
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=f"Auth request not found: {request_id}",
                )
            if row.get("status") != "approved":
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=f"Request {request_id} is not pending (status={row.get('status')}).",
                )
            resume_suffix = ""
            resume_payload = self.auth_gate.take_resume_payload(request_id)
            if resume_payload:
                resumed = await self._enqueue_resume(resume_payload, request_id=request_id)
                if resumed:
                    resume_suffix = " Auto-resume queued."
            return OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content=(
                    f"Approved {request_id} "
                    f"(tool={row.get('tool')}, scope={row.get('approvalScope', scope)})."
                    f"{resume_suffix}"
                ),
            )

        if action == "reject":
            if not args:
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content="Usage: /reject <request-id> [reason]  (or /auth reject <request-id> [reason])",
                )
            request_id = args[0].strip()
            if not self.auth_gate.is_approver_allowed(approver, aliases=approver_aliases):
                return _acl_denied_response(request_id)
            reason = " ".join(args[1:]).strip()
            row = self.auth_gate.reject(request_id, approver=approver, reason=reason)
            if not row:
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=f"Auth request not found: {request_id}",
                )
            if row.get("status") != "rejected":
                return OutboundMessage(
                    channel=msg.channel,
                    chat_id=msg.chat_id,
                    content=f"Request {request_id} is not pending (status={row.get('status')}).",
                )
            detail = f" reason={reason}" if reason else ""
            return OutboundMessage(
                channel=msg.channel,
                chat_id=msg.chat_id,
                content=f"Rejected {request_id} (tool={row.get('tool')}).{detail}",
            )

        return OutboundMessage(
            channel=msg.channel,
            chat_id=msg.chat_id,
            content="Unknown auth command. Use: /auth list | /approve <id> | /reject <id> [reason]",
        )
    
    async def _process_system_message(self, msg: InboundMessage) -> OutboundMessage | None:
        """
        Process a system message (e.g., subagent announce).
        
        The chat_id field contains "original_channel:original_chat_id" to route
        the response back to the correct destination.
        """
        logger.info(f"Processing system message from {msg.sender_id}")
        
        # Parse origin from chat_id (format: "channel:chat_id")
        if ":" in msg.chat_id:
            parts = msg.chat_id.split(":", 1)
            origin_channel = parts[0]
            origin_chat_id = parts[1]
        else:
            # Fallback
            origin_channel = "cli"
            origin_chat_id = msg.chat_id
        
        # Use the origin session for context
        session_key = f"{origin_channel}:{origin_chat_id}"
        session = self.sessions.get_or_create(session_key)
        
        # Update tool contexts
        message_tool = self.tools.get("message")
        if isinstance(message_tool, MessageTool):
            message_tool.set_context(origin_channel, origin_chat_id)
        
        spawn_tool = self.tools.get("spawn")
        if isinstance(spawn_tool, SpawnTool):
            spawn_tool.set_context(origin_channel, origin_chat_id)
        
        # Build messages with the announce content
        messages = self.context.build_messages(
            history=session.get_history(),
            current_message=msg.content
        )
        
        # Agent loop (limited for announce handling)
        iteration = 0
        final_content = None
        blocked_message: str | None = None
        
        while iteration < self.max_iterations:
            iteration += 1
            
            response = await self.provider.chat(
                messages=messages,
                tools=self.tools.get_definitions(),
                model=self.model
            )
            
            if response.has_tool_calls:
                tool_call_dicts = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments)
                        }
                    }
                    for tc in response.tool_calls
                ]
                messages = self.context.add_assistant_message(
                    messages, response.content, tool_call_dicts
                )
                
                for tool_call in response.tool_calls:
                    args_str = json.dumps(tool_call.arguments)
                    logger.debug(f"Executing tool: {tool_call.name} with arguments: {args_str}")
                    tool_context = {
                        "sessionKey": session_key,
                        "channel": origin_channel,
                        "chatId": origin_chat_id,
                        "senderId": msg.sender_id,
                        "resumePayload": {
                            "sessionKey": session_key,
                            "channel": origin_channel,
                            "chatId": origin_chat_id,
                            "senderId": msg.sender_id,
                            "content": msg.content,
                            "media": msg.media or [],
                            "metadata": msg.metadata or {},
                        },
                    }
                    result = await self.tools.execute(
                        tool_call.name,
                        tool_call.arguments,
                        context=tool_context,
                    )
                    if self._is_auth_required_result(result):
                        blocked_message = result
                        break
                    messages = self.context.add_tool_result(
                        messages, tool_call.id, tool_call.name, result
                    )
                if blocked_message:
                    final_content = blocked_message
                    break
            else:
                final_content = response.content
                break
        
        if final_content is None:
            final_content = "Background task completed."
        
        # Save to session (mark as system message in history)
        session.add_message("user", f"[System: {msg.sender_id}] {msg.content}")
        session.add_message("assistant", final_content)
        self.sessions.save(session)
        
        return OutboundMessage(
            channel=origin_channel,
            chat_id=origin_chat_id,
            content=final_content
        )

    @staticmethod
    def _build_resume_payload(msg: InboundMessage) -> dict[str, Any]:
        return {
            "sessionKey": msg.session_key,
            "channel": msg.channel,
            "chatId": msg.chat_id,
            "senderId": msg.sender_id,
            "content": msg.content,
            "media": msg.media or [],
            "metadata": msg.metadata or {},
        }

    @staticmethod
    def _build_approver_aliases(channel: str, sender_id: str) -> list[str]:
        aliases: list[str] = []
        normalized_sender = (sender_id or "").strip()
        if not normalized_sender:
            return aliases
        aliases.append(normalized_sender)
        aliases.append(f"{channel}:{normalized_sender}")
        if "|" in normalized_sender:
            for part in normalized_sender.split("|"):
                part = part.strip()
                if not part:
                    continue
                aliases.append(part)
                aliases.append(f"{channel}:{part}")
        deduped: list[str] = []
        for item in aliases:
            if item not in deduped:
                deduped.append(item)
        return deduped

    async def _enqueue_resume(self, payload: dict[str, Any], *, request_id: str) -> bool:
        channel = str(payload.get("channel") or "").strip()
        chat_id = str(payload.get("chatId") or "").strip()
        content = str(payload.get("content") or "").strip()
        if not channel or not chat_id or not content:
            return False
        media = payload.get("media")
        metadata = payload.get("metadata")
        inbound = InboundMessage(
            channel=channel,
            sender_id=str(payload.get("senderId") or "user"),
            chat_id=chat_id,
            content=content,
            media=media if isinstance(media, list) else [],
            metadata={
                **(metadata if isinstance(metadata, dict) else {}),
                "auth_resume": True,
                "auth_resume_request_id": request_id,
            },
        )
        await self.bus.publish_inbound(inbound)
        return True
    
    async def process_direct(self, content: str, session_key: str = "cli:direct") -> str:
        """
        Process a message directly (for CLI usage).
        
        Args:
            content: The message content.
            session_key: Session identifier.
        
        Returns:
            The agent's response.
        """
        try:
            channel, chat_id = parse_session_key(session_key)
        except ValueError:
            channel, chat_id = "cli", session_key or "direct"

        msg = InboundMessage(
            channel=channel,
            sender_id="user",
            chat_id=chat_id,
            content=content
        )
        
        response = await self._process_message(msg)
        return response.content if response else ""

    @staticmethod
    def _is_auth_required_result(result: str) -> bool:
        return isinstance(result, str) and result.startswith("AUTH_REQUIRED:")

    @staticmethod
    def _looks_like_shell_command(content: str) -> bool:
        text = (content or "").strip()
        if not text:
            return False
        if text.startswith("/"):
            return False
        if any(token in text for token in ("&&", "||", "|", ";", "$(", "`", ">", "<")):
            return True
        first_line = text.splitlines()[0].strip()
        matched = COMMAND_HEAD_RE.match(first_line)
        if not matched:
            return False
        head = matched.group(1).lower()
        return head in COMMAND_HEADS
