"""Memory Maze tools for agent: remember, recall, anchor."""

import json
from typing import Any

from nanobot.agent.tools.base import Tool


class RememberTool(Tool):
    """Tool to store a memory with optional tagging."""

    def __init__(self, memory_store):
        self._memory_store = memory_store

    @property
    def name(self) -> str:
        return "remember"

    @property
    def description(self) -> str:
        return (
            "Store a memory in the Memory Maze with optional tagging. "
            "Use this to remember important conversations, facts, decisions, or emotional moments. "
            "Set emotional_intensity > 6 for significant moments, is_amber=true for peak memories."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "The memory content to store",
                },
                "summary": {
                    "type": "string",
                    "description": "Brief summary of the memory (optional)",
                },
                "scene": {
                    "type": "string",
                    "enum": ["work", "family", "reflection", "crisis", "play"],
                    "description": "Scene context",
                },
                "project": {
                    "type": "string",
                    "description": "Related project (e.g. b-nanobot-os, ai-tree)",
                },
                "emotional_intensity": {
                    "type": "number",
                    "description": "Emotional intensity 0-10 (0=routine, 10=peak)",
                },
                "emotion_type": {
                    "type": "string",
                    "enum": ["joy", "pain", "tender", "crisis", "calm", "epiphany"],
                    "description": "Type of emotion",
                },
                "cognitive_type": {
                    "type": "string",
                    "enum": ["epiphany", "analysis", "decision", "question", "routine"],
                    "description": "Type of cognitive activity",
                },
                "persons": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "People involved (e.g. ['A', 'B'])",
                },
                "is_amber": {
                    "type": "boolean",
                    "description": "Mark as amber crystal (peak memory, never decays)",
                },
            },
            "required": ["content"],
        }

    async def execute(self, **kwargs: Any) -> str:
        try:
            content = kwargs.get("content", "")
            memory_id = self._memory_store.db.remember(
                content=content,
                role="assistant",
                summary=kwargs.get("summary"),
                scene=kwargs.get("scene"),
                project=kwargs.get("project"),
                emotional_intensity=kwargs.get("emotional_intensity", 0),
                emotion_type=kwargs.get("emotion_type"),
                cognitive_type=kwargs.get("cognitive_type", "routine"),
                persons=kwargs.get("persons"),
                is_amber=kwargs.get("is_amber", False),
            )
            tag_info = []
            if kwargs.get("emotional_intensity", 0) > 0:
                tag_info.append(f"emotion={kwargs['emotional_intensity']}")
            if kwargs.get("is_amber"):
                tag_info.append("AMBER")
            tags = f" [{', '.join(tag_info)}]" if tag_info else ""
            return f"Memory stored (id={memory_id}){tags}: {content[:80]}"
        except Exception as e:
            return f"Error storing memory: {e}"


class RecallTool(Tool):
    """Tool to search and retrieve memories."""

    def __init__(self, memory_store):
        self._memory_store = memory_store

    @property
    def name(self) -> str:
        return "recall"

    @property
    def description(self) -> str:
        return (
            "Search the Memory Maze for relevant memories. "
            "Can filter by text query, scene, project, persons, emotion level, and time range. "
            "Amber crystal memories (peak moments) are auto-included in results."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Text to search for in memories",
                },
                "scene": {
                    "type": "string",
                    "enum": ["work", "family", "reflection", "crisis", "play"],
                    "description": "Filter by scene context",
                },
                "project": {
                    "type": "string",
                    "description": "Filter by project",
                },
                "persons": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Filter by people involved",
                },
                "emotion_min": {
                    "type": "number",
                    "description": "Minimum emotional intensity (0-10)",
                },
                "days": {
                    "type": "integer",
                    "description": "Only search within last N days",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max results to return (default 5)",
                },
            },
        }

    async def execute(self, **kwargs: Any) -> str:
        try:
            results = self._memory_store.db.recall(
                query=kwargs.get("query"),
                scene=kwargs.get("scene"),
                project=kwargs.get("project"),
                persons=kwargs.get("persons"),
                emotion_min=kwargs.get("emotion_min", 0),
                days=kwargs.get("days"),
                limit=kwargs.get("limit", 5),
            )
            if not results:
                return "No memories found matching the query."

            lines = [f"Found {len(results)} memories:\n"]
            for r in results:
                amber = " [AMBER]" if r.get("is_amber") else ""
                emotion = f" (emotion={r['emotional_intensity']})" if r.get("emotional_intensity") else ""
                scene = f" [{r['scene']}]" if r.get("scene") else ""
                lines.append(
                    f"- id={r['id']}{amber}{emotion}{scene}: "
                    f"{r.get('summary') or r['content'][:120]}"
                )
            return "\n".join(lines)
        except Exception as e:
            return f"Error recalling memories: {e}"


class AnchorTool(Tool):
    """Tool to store anchored knowledge (beliefs, facts, schedules)."""

    def __init__(self, memory_store):
        self._memory_store = memory_store

    @property
    def name(self) -> str:
        return "anchor"

    @property
    def description(self) -> str:
        return (
            "Store an anchored knowledge item that never decays. "
            "Use for: beliefs (core values/principles), facts (key information), "
            "or schedules (time-bound tasks/events with expiry)."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": "Unique identifier for this anchor (e.g. 'mac_mini_ip', 'allowance_law')",
                },
                "anchor_type": {
                    "type": "string",
                    "enum": ["belief", "fact", "schedule"],
                    "description": "Type of anchor",
                },
                "name": {
                    "type": "string",
                    "description": "Human-readable name",
                },
                "content": {
                    "type": "string",
                    "description": "The knowledge content",
                },
                "strength": {
                    "type": "number",
                    "description": "Importance strength 0-10 (default 5)",
                },
                "expires_at": {
                    "type": "string",
                    "description": "Expiry time in ISO format (for schedules only)",
                },
            },
            "required": ["id", "anchor_type", "name"],
        }

    async def execute(self, **kwargs: Any) -> str:
        try:
            self._memory_store.db.set_anchor(
                anchor_id=kwargs["id"],
                anchor_type=kwargs["anchor_type"],
                name=kwargs["name"],
                content=kwargs.get("content"),
                strength=kwargs.get("strength", 5.0),
                expires_at=kwargs.get("expires_at"),
            )
            return f"Anchor stored: [{kwargs['anchor_type']}] {kwargs['name']}"
        except Exception as e:
            return f"Error storing anchor: {e}"


class HeartbeatTool(Tool):
    """Tool to run nightly memory consolidation."""

    def __init__(self, memory_store):
        self._memory_store = memory_store

    @property
    def name(self) -> str:
        return "heartbeat"

    @property
    def description(self) -> str:
        return (
            "Run Memory Maze nightly consolidation (Heartbeat). "
            "Three phases: Dusk (decay routine memories, cleanup expired anchors), "
            "Dream (cross-link today's memories with history, discover resonance chains, "
            "distill amber crystals, reinforce beliefs), "
            "Dawn (generate morning brief with insights). "
            "Normally runs automatically at night; can be triggered manually."
        )

    @property
    def parameters(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {},
        }

    async def execute(self, **kwargs: Any) -> str:
        try:
            from nanobot.agent.heartbeat import Heartbeat

            heartbeat = Heartbeat(self._memory_store.db)
            report = heartbeat.run()
            return report.to_markdown()
        except Exception as e:
            return f"Error running heartbeat: {e}"
