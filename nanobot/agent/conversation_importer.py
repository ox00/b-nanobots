"""Conversation Importer — Import historical conversations into Memory Maze.

Two-pass LLM extraction pipeline:
  Pass 1 (Outline): Read conversation chunks → generate scene outline with key moments
  Pass 2 (Extract): For each key moment → extract structured memories (Episode/Moment/Anchor)

The sentence-transformers model is just an encoder (similarity indexing), not an
understander. The LLM does the understanding — extracting meaning, emotion, cognitive
significance. sentence-transformers then embeds the extracted summaries for future
semantic retrieval.

Usage:
    # CLI
    python -m nanobot.agent.conversation_importer /path/to/conversations/ [--dry-run]

    # Programmatic
    importer = ConversationImporter(db, provider_config)
    await importer.import_folder(Path("/path/to/conversations/"))
"""

import asyncio
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger


# ─── Conversation Parser ───────────────────────────────────────────

@dataclass
class ConversationTurn:
    """A single turn in a conversation."""
    role: str          # "user" or "assistant"
    content: str       # raw markdown content
    line_start: int    # line number in source file
    line_end: int


@dataclass
class ConversationSegment:
    """A chunk of conversation turns for LLM processing."""
    turns: list[ConversationTurn]
    source_file: str
    segment_index: int
    total_segments: int

    @property
    def text(self) -> str:
        """Reconstruct conversation text for LLM input."""
        parts = []
        for t in self.turns:
            label = "A" if t.role == "user" else "B/C"
            parts.append(f"【{label}】\n{t.content}")
        return "\n\n".join(parts)

    @property
    def char_count(self) -> int:
        return sum(len(t.content) for t in self.turns)

    @property
    def turn_range(self) -> str:
        if self.turns:
            return f"turns {self.turns[0].line_start}-{self.turns[-1].line_end}"
        return "empty"


def parse_conversation(text: str, source_file: str = "") -> list[ConversationTurn]:
    """Parse a markdown conversation file into turns.

    Expected format:
        ## 🧑‍💻 User
        [content]
        ---
        ## 🤖 Assistant
        [content]
        ---
    """
    turns: list[ConversationTurn] = []
    lines = text.split("\n")

    current_role = None
    current_lines: list[str] = []
    current_start = 0

    for i, line in enumerate(lines, 1):
        stripped = line.strip()

        # Detect role markers
        if stripped.startswith("## ") and "User" in stripped:
            # Save previous turn
            if current_role and current_lines:
                content = "\n".join(current_lines).strip()
                if content:
                    turns.append(ConversationTurn(
                        role=current_role,
                        content=content,
                        line_start=current_start,
                        line_end=i - 1,
                    ))
            current_role = "user"
            current_lines = []
            current_start = i
        elif stripped.startswith("## ") and "Assistant" in stripped:
            # Save previous turn
            if current_role and current_lines:
                content = "\n".join(current_lines).strip()
                if content:
                    turns.append(ConversationTurn(
                        role=current_role,
                        content=content,
                        line_start=current_start,
                        line_end=i - 1,
                    ))
            current_role = "assistant"
            current_lines = []
            current_start = i
        elif stripped == "---":
            # Separator — skip (content boundary, not content)
            continue
        elif current_role:
            current_lines.append(line)

    # Don't forget the last turn
    if current_role and current_lines:
        content = "\n".join(current_lines).strip()
        if content:
            turns.append(ConversationTurn(
                role=current_role,
                content=content,
                line_start=current_start,
                line_end=len(lines),
            ))

    logger.info(
        f"Parsed {source_file}: {len(turns)} turns, "
        f"{sum(len(t.content) for t in turns)} chars"
    )
    return turns


def segment_conversation(
    turns: list[ConversationTurn],
    source_file: str = "",
    max_chars: int = 60_000,
    overlap_turns: int = 2,
) -> list[ConversationSegment]:
    """Split conversation turns into segments for LLM processing.

    Each segment stays under max_chars while keeping turn boundaries intact.
    Overlap ensures context continuity between segments.

    Args:
        turns: Parsed conversation turns.
        source_file: Source filename for metadata.
        max_chars: Max characters per segment (~15K tokens for CJK).
        overlap_turns: Number of turns to overlap between segments.
    """
    if not turns:
        return []

    segments: list[ConversationSegment] = []
    current_turns: list[ConversationTurn] = []
    current_chars = 0

    for turn in turns:
        turn_chars = len(turn.content)

        # If single turn exceeds limit, add it as its own segment
        if turn_chars > max_chars:
            if current_turns:
                segments.append(ConversationSegment(
                    turns=current_turns,
                    source_file=source_file,
                    segment_index=len(segments),
                    total_segments=0,  # filled later
                ))
                current_turns = current_turns[-overlap_turns:] if overlap_turns else []
                current_chars = sum(len(t.content) for t in current_turns)

            segments.append(ConversationSegment(
                turns=[turn],
                source_file=source_file,
                segment_index=len(segments),
                total_segments=0,
            ))
            current_turns = [turn] if overlap_turns else []
            current_chars = turn_chars if overlap_turns else 0
            continue

        if current_chars + turn_chars > max_chars and current_turns:
            segments.append(ConversationSegment(
                turns=current_turns,
                source_file=source_file,
                segment_index=len(segments),
                total_segments=0,
            ))
            current_turns = current_turns[-overlap_turns:] if overlap_turns else []
            current_chars = sum(len(t.content) for t in current_turns)

        current_turns.append(turn)
        current_chars += turn_chars

    if current_turns:
        segments.append(ConversationSegment(
            turns=current_turns,
            source_file=source_file,
            segment_index=len(segments),
            total_segments=0,
        ))

    # Fill total_segments
    for seg in segments:
        seg.total_segments = len(segments)

    logger.info(
        f"Segmented {source_file}: {len(segments)} segments from {len(turns)} turns"
    )
    return segments


# ─── LLM Extraction ───────────────────────────────────────────────

PASS1_OUTLINE_PROMPT = """\
你是 B-nanobot OS 的记忆导入系统。你正在阅读A与B/C的历史对话片段。

请分析这段对话，输出一个JSON数组。每个元素代表对话中的一个「关键时刻」。

对于每个关键时刻，提取：
- "type": "episode" | "moment" | "anchor"
  - episode: 一个完整的对话场景/主题段落（宏观）
  - moment: 一个具体的情感高峰、认知突破、重要决定
  - anchor: 一个需要永久记住的事实、信念、或承诺
- "summary": 中文简要描述（2-4句话）
- "detail": 更详细的内容（可以长一些，保留关键原文）
- "scene": "work" | "family" | "reflection" | "crisis" | "play"
- "project": 相关项目（如 "b-nanobot-os", "ai-tree", "phoenix"），没有则 null
- "persons": 涉及的人物列表，如 ["A", "B", "C"]
- "emotional_intensity": 0-10，0=日常，10=极致峰值
- "emotion_type": "joy" | "pain" | "tender" | "crisis" | "calm" | "epiphany" | null
- "cognitive_type": "epiphany" | "analysis" | "decision" | "question" | "routine"
- "is_amber": true 如果这是一个极为重要的记忆（情感≥7 或 重大决定/顿悟）
- "belief": 如果这是一个信念/价值观/承诺，写出信念内容；否则 null
- "fact": 如果这是一个需要记住的事实，写出事实；否则 null
- "turn_range": [开始turn序号, 结束turn序号]，估计的对话范围

注意事项：
- 不要把所有内容都标为重要，日常对话标为 routine
- 情感强度要校准：普通开心=3，深度感动=6，人生转折=9
- **amber 要非常克制**：一个 segment 最多 1-3 个 amber，只标记真正的峰值记忆
- 宁可少提取高质量的记忆，也不要大量低质量的
- 一个 segment 通常产出 3-8 个关键时刻（不要超过 10 个）
- 信念/事实用 anchor 类型
- 不要重复提取同一主题的记忆，合并相似内容

对话内容（segment {segment_index}/{total_segments} of {source_file}）：

{conversation_text}

请只输出JSON数组，不要其他文字。"""


@dataclass
class ExtractedMemory:
    """A memory extracted by the LLM."""
    type: str          # episode, moment, anchor
    summary: str
    detail: str
    scene: str | None
    project: str | None
    persons: list[str]
    emotional_intensity: float
    emotion_type: str | None
    cognitive_type: str
    is_amber: bool
    belief: str | None
    fact: str | None
    source_file: str
    segment_index: int


@dataclass
class ImportReport:
    """Results of an import run."""
    started_at: str = ""
    finished_at: str = ""
    files_processed: int = 0
    segments_processed: int = 0
    memories_stored: int = 0
    anchors_stored: int = 0
    ambers_stored: int = 0
    errors: list[str] = field(default_factory=list)

    def to_markdown(self) -> str:
        lines = [
            f"# Import Report — {self.started_at[:10]}",
            "",
            f"- Files processed: {self.files_processed}",
            f"- Segments processed: {self.segments_processed}",
            f"- Memories stored: {self.memories_stored}",
            f"- Anchors stored: {self.anchors_stored}",
            f"- Amber memories: {self.ambers_stored}",
        ]
        if self.errors:
            lines.append(f"\n## Errors ({len(self.errors)})")
            for e in self.errors[:20]:
                lines.append(f"- {e}")
        lines.append(f"\nFinished: {self.finished_at}")
        return "\n".join(lines)


class ConversationImporter:
    """Import historical conversations into Memory Maze.

    Uses LLM to understand conversation content, then stores structured
    memories with vector embeddings for future retrieval.
    """

    def __init__(
        self,
        db,
        api_key: str | None = None,
        api_base: str | None = None,
        model: str = "gemini-2.0-flash",
        provider_name: str = "vllm",
        max_chars_per_segment: int = 60_000,
        dry_run: bool = False,
    ):
        """
        Args:
            db: MemoryDB instance.
            api_key: LLM API key.
            api_base: LLM API base URL.
            model: Model for extraction (use fast/cheap model like Gemini Flash).
            provider_name: Provider name for LiteLLMProvider.
            max_chars_per_segment: Max chars per segment sent to LLM.
            dry_run: If True, parse and extract but don't store.
        """
        self.db = db
        self.api_key = api_key
        self.api_base = api_base
        self.model = model
        self.provider_name = provider_name
        self.max_chars_per_segment = max_chars_per_segment
        self.dry_run = dry_run
        self._provider = None

    @property
    def provider(self):
        """Lazy-init LLM provider."""
        if self._provider is None:
            from nanobot.providers.litellm_provider import LiteLLMProvider
            self._provider = LiteLLMProvider(
                api_key=self.api_key,
                api_base=self.api_base,
                default_model=self.model,
                provider_name=self.provider_name,
            )
        return self._provider

    async def _call_llm(self, prompt: str, max_tokens: int = 16384) -> str:
        """Call LLM and return text response."""
        response = await self.provider.chat(
            messages=[{"role": "user", "content": prompt}],
            model=self.model,
            max_tokens=max_tokens,
            temperature=0.3,  # Low temperature for extraction accuracy
        )
        return response.content or ""

    def _parse_llm_json(self, text: str) -> list[dict]:
        """Extract JSON array from LLM response.

        Handles: markdown fences, truncated JSON (extracts complete objects),
        and various LLM output quirks.
        """
        # Strip markdown code fences
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
            text = text.strip()

        # Try direct parse first
        try:
            result = json.loads(text)
            if isinstance(result, list):
                return result
            return [result]
        except json.JSONDecodeError:
            pass

        # Try to find complete JSON array
        match = re.search(r'\[.*\]', text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        # Handle truncated JSON: extract individual complete objects
        # Find all complete {...} blocks at the top level of an array
        objects = []
        depth = 0
        obj_start = None
        in_string = False
        escape_next = False

        for i, ch in enumerate(text):
            if escape_next:
                escape_next = False
                continue
            if ch == '\\' and in_string:
                escape_next = True
                continue
            if ch == '"' and not escape_next:
                in_string = not in_string
                continue
            if in_string:
                continue

            if ch == '{':
                if depth == 0:
                    obj_start = i
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0 and obj_start is not None:
                    obj_text = text[obj_start:i + 1]
                    try:
                        obj = json.loads(obj_text)
                        objects.append(obj)
                    except json.JSONDecodeError:
                        pass
                    obj_start = None

        if objects:
            logger.info(
                f"Recovered {len(objects)} objects from truncated JSON"
            )
            return objects

        logger.warning(f"Failed to parse LLM JSON")
        logger.debug(f"Raw LLM output: {text[:500]}")
        return []

    async def extract_from_segment(
        self, segment: ConversationSegment
    ) -> list[ExtractedMemory]:
        """Run Pass 1 extraction on a single segment."""
        prompt = PASS1_OUTLINE_PROMPT.format(
            segment_index=segment.segment_index + 1,
            total_segments=segment.total_segments,
            source_file=segment.source_file,
            conversation_text=segment.text,
        )

        logger.info(
            f"Extracting segment {segment.segment_index + 1}/{segment.total_segments} "
            f"({segment.char_count} chars, {len(segment.turns)} turns) "
            f"from {segment.source_file}"
        )

        raw = await self._call_llm(prompt)
        items = self._parse_llm_json(raw)

        memories = []
        for item in items:
            try:
                mem = ExtractedMemory(
                    type=item.get("type", "moment"),
                    summary=item.get("summary", ""),
                    detail=item.get("detail", ""),
                    scene=item.get("scene"),
                    project=item.get("project"),
                    persons=item.get("persons", []),
                    emotional_intensity=float(item.get("emotional_intensity", 0)),
                    emotion_type=item.get("emotion_type"),
                    cognitive_type=item.get("cognitive_type", "routine"),
                    is_amber=bool(item.get("is_amber", False)),
                    belief=item.get("belief"),
                    fact=item.get("fact"),
                    source_file=segment.source_file,
                    segment_index=segment.segment_index,
                )
                memories.append(mem)
            except (KeyError, ValueError, TypeError) as e:
                logger.warning(f"Skipping malformed extraction: {e}")

        logger.info(
            f"  → Extracted {len(memories)} memories "
            f"({sum(1 for m in memories if m.is_amber)} amber)"
        )
        return memories

    def store_memory(self, mem: ExtractedMemory, report: ImportReport) -> None:
        """Store an extracted memory into Memory Maze."""
        if self.dry_run:
            report.memories_stored += 1
            if mem.is_amber:
                report.ambers_stored += 1
            return

        # Store as a memory
        content = mem.detail if mem.detail else mem.summary
        session_id = f"import:{mem.source_file}:seg{mem.segment_index}"

        memory_id = self.db.remember(
            content=content,
            role="assistant",  # Extracted by import system
            summary=mem.summary,
            session_id=session_id,
            scene=mem.scene,
            project=mem.project,
            emotional_intensity=mem.emotional_intensity,
            emotion_type=mem.emotion_type,
            cognitive_type=mem.cognitive_type,
            persons=mem.persons if mem.persons else None,
            is_amber=mem.is_amber,
        )
        report.memories_stored += 1

        if mem.is_amber:
            report.ambers_stored += 1

        # Store beliefs as anchors
        if mem.belief and mem.type == "anchor":
            anchor_id = f"import_{mem.source_file}_{report.anchors_stored}"
            anchor_id = re.sub(r'[^a-zA-Z0-9_-]', '_', anchor_id)
            self.db.set_anchor(
                anchor_id=anchor_id,
                anchor_type="belief",
                name=mem.summary[:80],
                content=mem.belief,
                strength=min(mem.emotional_intensity, 10.0),
            )
            report.anchors_stored += 1

        # Store facts as anchors
        if mem.fact and mem.type == "anchor":
            anchor_id = f"import_fact_{mem.source_file}_{report.anchors_stored}"
            anchor_id = re.sub(r'[^a-zA-Z0-9_-]', '_', anchor_id)
            self.db.set_anchor(
                anchor_id=anchor_id,
                anchor_type="fact",
                name=mem.summary[:80],
                content=mem.fact,
                strength=5.0,
            )
            report.anchors_stored += 1

        # Update relationships
        if mem.persons:
            for person in mem.persons:
                if person and person not in ("A",):  # Skip self
                    try:
                        self.db.update_relationship(
                            person=person,
                            emotional_valence=mem.emotional_intensity / 10.0,
                        )
                    except Exception:
                        pass

    async def import_file(
        self,
        file_path: Path,
        report: ImportReport,
    ) -> list[ExtractedMemory]:
        """Import a single conversation file."""
        logger.info(f"Importing: {file_path.name}")

        text = file_path.read_text(encoding="utf-8")
        turns = parse_conversation(text, source_file=file_path.name)

        if not turns:
            report.errors.append(f"{file_path.name}: no turns found")
            return []

        segments = segment_conversation(
            turns,
            source_file=file_path.name,
            max_chars=self.max_chars_per_segment,
        )

        all_memories: list[ExtractedMemory] = []

        for segment in segments:
            try:
                memories = await self.extract_from_segment(segment)
                for mem in memories:
                    self.store_memory(mem, report)
                all_memories.extend(memories)
                report.segments_processed += 1
            except Exception as e:
                error_msg = (
                    f"{file_path.name} seg {segment.segment_index}: {e}"
                )
                logger.error(error_msg)
                report.errors.append(error_msg)

            # Rate limit: small delay between segments
            await asyncio.sleep(0.5)

        report.files_processed += 1
        logger.info(
            f"Completed {file_path.name}: "
            f"{len(all_memories)} memories from {len(segments)} segments"
        )
        return all_memories

    async def import_folder(
        self,
        folder: Path,
        pattern: str = "*.md",
    ) -> ImportReport:
        """Import all conversation files from a folder.

        Args:
            folder: Path to folder containing conversation .md files.
            pattern: Glob pattern for files to import.

        Returns:
            ImportReport with statistics.
        """
        report = ImportReport(started_at=datetime.now().isoformat())

        files = sorted(folder.glob(pattern))
        # Filter out non-conversation files (e.g. outlines)
        files = [f for f in files if not f.name.startswith("outline")]

        logger.info(f"Found {len(files)} files in {folder}")

        for file_path in files:
            try:
                await self.import_file(file_path, report)
            except Exception as e:
                error_msg = f"{file_path.name}: {e}"
                logger.error(error_msg)
                report.errors.append(error_msg)

        report.finished_at = datetime.now().isoformat()
        logger.info(f"Import complete: {report.to_markdown()}")
        return report

    async def preview_file(self, file_path: Path) -> dict:
        """Preview what would be extracted from a file (dry run on first segment).

        Useful for testing the extraction quality before full import.
        """
        text = file_path.read_text(encoding="utf-8")
        turns = parse_conversation(text, source_file=file_path.name)
        segments = segment_conversation(
            turns,
            source_file=file_path.name,
            max_chars=self.max_chars_per_segment,
        )

        if not segments:
            return {"error": "No segments found", "turns": len(turns)}

        # Extract only the first segment
        memories = await self.extract_from_segment(segments[0])

        return {
            "file": file_path.name,
            "total_turns": len(turns),
            "total_segments": len(segments),
            "preview_segment": {
                "index": 0,
                "turns": len(segments[0].turns),
                "chars": segments[0].char_count,
            },
            "extracted_memories": [
                {
                    "type": m.type,
                    "summary": m.summary,
                    "scene": m.scene,
                    "emotional_intensity": m.emotional_intensity,
                    "emotion_type": m.emotion_type,
                    "cognitive_type": m.cognitive_type,
                    "is_amber": m.is_amber,
                    "persons": m.persons,
                    "belief": m.belief,
                }
                for m in memories
            ],
        }


# ─── CLI Entry Point ──────────────────────────────────────────────

async def _run_cli():
    """CLI entry point for conversation import."""
    import sys

    if len(sys.argv) < 2:
        print("Usage: python -m nanobot.agent.conversation_importer <folder> [--dry-run] [--preview <file>]")
        sys.exit(1)

    folder = Path(sys.argv[1])

    # Load config
    config_path = Path.home() / ".nanobot" / "config.json"
    if not config_path.exists():
        print(f"Config not found at {config_path}")
        sys.exit(1)

    with open(config_path) as f:
        config = json.load(f)

    # Init DB
    workspace = Path(config.get("agents", {}).get("defaults", {}).get(
        "workspace", "~/.nanobot/workspace"
    )).expanduser()
    db_path = workspace / "memory" / "memory_maze.db"

    from nanobot.agent.memory_db import MemoryDB
    db = MemoryDB(db_path)

    # Get provider config
    provider_cfg = config.get("providers", {}).get("vllm", {})
    api_key = provider_cfg.get("apiKey")
    api_base = provider_cfg.get("apiBase")

    dry_run = "--dry-run" in sys.argv

    importer = ConversationImporter(
        db=db,
        api_key=api_key,
        api_base=api_base,
        model="gemini-2.0-flash",
        provider_name="vllm",
        dry_run=dry_run,
    )

    # Preview mode
    if "--preview" in sys.argv:
        idx = sys.argv.index("--preview")
        if idx + 1 < len(sys.argv):
            preview_file = Path(sys.argv[idx + 1])
            result = await importer.preview_file(preview_file)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            db.close()
            return

    # Full import
    if not folder.is_dir():
        print(f"Not a directory: {folder}")
        sys.exit(1)

    report = await importer.import_folder(folder)
    print(report.to_markdown())
    db.close()


def main():
    asyncio.run(_run_cli())


if __name__ == "__main__":
    main()
