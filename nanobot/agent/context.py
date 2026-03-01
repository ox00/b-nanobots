"""Context builder for assembling agent prompts."""

import base64
import mimetypes
from pathlib import Path
from typing import Any

from nanobot.agent.memory import MemoryStore
from nanobot.agent.skills import SkillsLoader


class ContextBuilder:
    """
    Builds the context (system prompt + messages) for the agent.

    Assembles bootstrap files, memory, skills, and conversation history
    into a coherent prompt for the LLM.

    Three-tier loading architecture:
    - Layer 0 (CORE): Always loaded into system prompt (~3500 tokens)
    - Layer 1 (CONTEXT): Listed as available, agent loads via read_file when needed
    - Layer 2 (ARCHIVE): Full versions of core files + memory, accessed via tools
    """

    # Layer 0: Always loaded - minimal core for identity & behavior
    CORE_FILES = ["SOUL_CORE.md", "AGENTS.md", "USER.md"]

    # Layer 1: Available for on-demand loading - loaded when conversation needs them
    CONTEXT_FILES = ["KEYSTONES.md", "GARDEN.md", "README.md", "TOOLS.md"]

    # Layer 2: Full archive versions - agent reads via tools when deep context needed
    ARCHIVE_FILES = ["SOUL.md", "IDENTITY.md"]

    # Legacy: original flat list (used as fallback if SOUL_CORE.md doesn't exist)
    BOOTSTRAP_FILES = ["AGENTS.md", "SOUL.md", "USER.md", "TOOLS.md", "IDENTITY.md", "KEYSTONES.md", "README.md", "GARDEN.md"]
    
    def __init__(self, workspace: Path, bridge_context: str = ""):
        self.workspace = workspace
        self.memory = MemoryStore(workspace)
        self.skills = SkillsLoader(workspace)
        self.bridge_context = bridge_context.strip()
    
    def build_system_prompt(self, skill_names: list[str] | None = None) -> str:
        """
        Build the system prompt from bootstrap files, memory, and skills.
        
        Args:
            skill_names: Optional list of skills to include.
        
        Returns:
            Complete system prompt.
        """
        parts = []
        
        # Core identity
        parts.append(self._get_identity())

        # Runtime bridge snapshot (if available)
        if self.bridge_context:
            parts.append(f"# B-nanobot Bridge\n\n{self.bridge_context}")
        
        # Bootstrap files
        bootstrap = self._load_bootstrap_files()
        if bootstrap:
            parts.append(bootstrap)
        
        # Memory context
        memory = self.memory.get_memory_context()
        if memory:
            parts.append(f"# Memory\n\n{memory}")
        
        # Skills - progressive loading
        # 1. Always-loaded skills: include full content
        always_skills = self.skills.get_always_skills()
        if always_skills:
            always_content = self.skills.load_skills_for_context(always_skills)
            if always_content:
                parts.append(f"# Active Skills\n\n{always_content}")
        
        # 2. Available skills: only show summary (agent uses read_file to load)
        skills_summary = self.skills.build_skills_summary()
        if skills_summary:
            parts.append(f"""# Skills

The following skills extend your capabilities. To use a skill, read its SKILL.md file using the read_file tool.
Skills with available="false" need dependencies installed first - you can try installing them with apt/brew.

{skills_summary}""")
        
        return "\n\n---\n\n".join(parts)
    
    def _get_identity(self) -> str:
        """Get the core identity section."""
        from datetime import datetime
        now = datetime.now().strftime("%Y-%m-%d %H:%M (%A)")
        workspace_path = str(self.workspace.expanduser().resolve())
        
        return f"""# nanobot 🐈

You are nanobot, a helpful AI assistant. You have access to tools that allow you to:
- Read, write, and edit files
- Execute shell commands
- Search the web and fetch web pages
- Send messages to users on chat channels
- Spawn subagents for complex background tasks

## Current Time
{now}

## Workspace
Your workspace is at: {workspace_path}
- Memory files: {workspace_path}/memory/MEMORY.md
- Daily notes: {workspace_path}/memory/YYYY-MM-DD.md
- Custom skills: {workspace_path}/skills/{{skill-name}}/SKILL.md

IMPORTANT: When responding to direct questions or conversations, reply directly with your text response.
Only use the 'message' tool when you need to send a message to a specific chat channel (like WhatsApp).
For normal conversation, just respond with text - do not call the message tool.

Always be helpful, accurate, and concise. When using tools, explain what you're doing.
When remembering something, write to {workspace_path}/memory/MEMORY.md"""
    
    def _use_tiered_loading(self) -> bool:
        """Check if tiered loading is available (SOUL_CORE.md exists)."""
        return (self.workspace / "SOUL_CORE.md").exists()

    def _load_bootstrap_files(self) -> str:
        """Load bootstrap files using tiered or legacy strategy."""
        if self._use_tiered_loading():
            return self._load_tiered_bootstrap()
        return self._load_legacy_bootstrap()

    def _load_legacy_bootstrap(self) -> str:
        """Legacy: load all bootstrap files flat (original behavior)."""
        parts = []
        for filename in self.BOOTSTRAP_FILES:
            file_path = self.workspace / filename
            if file_path.exists():
                content = file_path.read_text(encoding="utf-8")
                parts.append(f"## {filename}\n\n{content}")
        return "\n\n".join(parts) if parts else ""

    def _load_tiered_bootstrap(self) -> str:
        """Three-tier loading: core inline, context/archive as references."""
        parts = []

        # Layer 0: Core files - always loaded inline
        for filename in self.CORE_FILES:
            file_path = self.workspace / filename
            if file_path.exists():
                content = file_path.read_text(encoding="utf-8")
                parts.append(f"## {filename}\n\n{content}")

        # Layer 1 + 2: Build a reference index for on-demand loading
        available_refs = []
        for filename in self.CONTEXT_FILES:
            file_path = self.workspace / filename
            if file_path.exists():
                first_line = file_path.read_text(encoding="utf-8").split("\n", 1)[0].strip("# \n")
                available_refs.append(f"- **{filename}**: {first_line}")

        for filename in self.ARCHIVE_FILES:
            file_path = self.workspace / filename
            if file_path.exists():
                available_refs.append(f"- **{filename}** (full archive): use `read_file` for deep context")

        # Also check for IDENTITY_CORE.md as a middle ground
        identity_core = self.workspace / "IDENTITY_CORE.md"
        if identity_core.exists():
            content = identity_core.read_text(encoding="utf-8")
            parts.append(f"## IDENTITY_CORE.md\n\n{content}")

        if available_refs:
            refs_text = "\n".join(available_refs)
            parts.append(f"## Extended Context (load with read_file when needed)\n\n{refs_text}")

        return "\n\n".join(parts) if parts else ""
    
    def build_messages(
        self,
        history: list[dict[str, Any]],
        current_message: str,
        skill_names: list[str] | None = None,
        media: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Build the complete message list for an LLM call.

        Args:
            history: Previous conversation messages.
            current_message: The new user message.
            skill_names: Optional skills to include.
            media: Optional list of local file paths for images/media.

        Returns:
            List of messages including system prompt.
        """
        messages = []

        # System prompt
        system_prompt = self.build_system_prompt(skill_names)
        messages.append({"role": "system", "content": system_prompt})

        # History
        messages.extend(history)

        # Current message (with optional image attachments)
        user_content = self._build_user_content(current_message, media)
        messages.append({"role": "user", "content": user_content})

        return messages

    def _build_user_content(self, text: str, media: list[str] | None) -> str | list[dict[str, Any]]:
        """Build user message content with optional base64-encoded images."""
        if not media:
            return text
        
        images = []
        for path in media:
            p = Path(path)
            mime, _ = mimetypes.guess_type(path)
            if not p.is_file() or not mime or not mime.startswith("image/"):
                continue
            b64 = base64.b64encode(p.read_bytes()).decode()
            images.append({"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}})
        
        if not images:
            return text
        return images + [{"type": "text", "text": text}]
    
    def add_tool_result(
        self,
        messages: list[dict[str, Any]],
        tool_call_id: str,
        tool_name: str,
        result: str
    ) -> list[dict[str, Any]]:
        """
        Add a tool result to the message list.
        
        Args:
            messages: Current message list.
            tool_call_id: ID of the tool call.
            tool_name: Name of the tool.
            result: Tool execution result.
        
        Returns:
            Updated message list.
        """
        messages.append({
            "role": "tool",
            "tool_call_id": tool_call_id,
            "name": tool_name,
            "content": result
        })
        return messages
    
    def add_assistant_message(
        self,
        messages: list[dict[str, Any]],
        content: str | None,
        tool_calls: list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        """
        Add an assistant message to the message list.
        
        Args:
            messages: Current message list.
            content: Message content.
            tool_calls: Optional tool calls.
        
        Returns:
            Updated message list.
        """
        msg: dict[str, Any] = {"role": "assistant", "content": content or ""}
        
        if tool_calls:
            msg["tool_calls"] = tool_calls
        
        messages.append(msg)
        return messages
