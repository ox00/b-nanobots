"""Memory system for persistent agent memory.

Supports two layers:
- Markdown layer: Daily notes (memory/YYYY-MM-DD.md) and long-term memory (MEMORY.md)
- SQLite layer (Memory Maze): Structured storage with attention-weighted retrieval
"""

from pathlib import Path
from datetime import datetime

from nanobot.utils.helpers import ensure_dir, today_date


class MemoryStore:
    """
    Memory system for the agent.

    Combines lightweight Markdown files with structured SQLite storage.
    The Markdown layer is always available. The SQLite layer (MemoryDB)
    is initialized on first use and provides structured recall.
    """

    def __init__(self, workspace: Path):
        self.workspace = workspace
        self.memory_dir = ensure_dir(workspace / "memory")
        self.memory_file = self.memory_dir / "MEMORY.md"
        self._db = None

    @property
    def db(self):
        """Lazy-init SQLite memory database."""
        if self._db is None:
            from nanobot.agent.memory_db import MemoryDB
            db_path = self.memory_dir / "memory_maze.db"
            self._db = MemoryDB(db_path)
        return self._db

    # ─── Markdown Layer (original) ───────────────────────────────

    def get_today_file(self) -> Path:
        """Get path to today's memory file."""
        return self.memory_dir / f"{today_date()}.md"

    def read_today(self) -> str:
        """Read today's memory notes."""
        today_file = self.get_today_file()
        if today_file.exists():
            return today_file.read_text(encoding="utf-8")
        return ""

    def append_today(self, content: str) -> None:
        """Append content to today's memory notes."""
        today_file = self.get_today_file()

        if today_file.exists():
            existing = today_file.read_text(encoding="utf-8")
            content = existing + "\n" + content
        else:
            header = f"# {today_date()}\n\n"
            content = header + content

        today_file.write_text(content, encoding="utf-8")

    def read_long_term(self) -> str:
        """Read long-term memory (MEMORY.md)."""
        if self.memory_file.exists():
            return self.memory_file.read_text(encoding="utf-8")
        return ""

    def write_long_term(self, content: str) -> None:
        """Write to long-term memory (MEMORY.md)."""
        self.memory_file.write_text(content, encoding="utf-8")

    def get_recent_memories(self, days: int = 7) -> str:
        """Get memories from the last N days."""
        from datetime import timedelta

        memories = []
        today = datetime.now().date()

        for i in range(days):
            date = today - timedelta(days=i)
            date_str = date.strftime("%Y-%m-%d")
            file_path = self.memory_dir / f"{date_str}.md"

            if file_path.exists():
                content = file_path.read_text(encoding="utf-8")
                memories.append(content)

        return "\n\n---\n\n".join(memories)

    def list_memory_files(self) -> list[Path]:
        """List all memory files sorted by date (newest first)."""
        if not self.memory_dir.exists():
            return []

        files = list(self.memory_dir.glob("????-??-??.md"))
        return sorted(files, reverse=True)

    # ─── Combined Context ────────────────────────────────────────

    def get_memory_context(self) -> str:
        """
        Get memory context for the agent.

        Combines Markdown long-term memory, today's notes,
        and SQLite structured context (anchors + high-value memories).
        """
        parts = []

        # Long-term memory (Markdown)
        long_term = self.read_long_term()
        if long_term:
            parts.append("## Long-term Memory\n" + long_term)

        # Today's notes (Markdown)
        today = self.read_today()
        if today:
            parts.append("## Today's Notes\n" + today)

        # Structured memory context (SQLite - anchors, important memories)
        try:
            db_context = self.db.get_memory_context()
            if db_context:
                parts.append("## Structured Memory\n" + db_context)
        except Exception:
            # SQLite layer is optional - graceful degradation
            pass

        return "\n\n".join(parts) if parts else ""
