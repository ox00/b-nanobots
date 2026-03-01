"""Memory Maze - SQLite-based structured memory with attention-weighted retrieval.

Implements a biologically-inspired memory system:
- Memories are dynamic (reconsolidation on recall)
- Peak emotions/cognition are auto-tagged (amber crystals)
- Anchored facts/beliefs/schedules never decay
- Routine memories decay over time
- Multi-dimensional retrieval (scene, relationship, belief, recency)
- Semantic vector search via sentence-transformers embeddings
"""

import json
import sqlite3
import struct
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


def _encode_vector(vec) -> bytes:
    """Pack a float32 list into compact bytes."""
    return struct.pack(f"{len(vec)}f", *vec)


def _decode_vector(data: bytes) -> list[float]:
    """Unpack bytes back to float32 list."""
    n = len(data) // 4
    return list(struct.unpack(f"{n}f", data))


def _cosine_sim(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class MemoryDB:
    """SQLite-backed structured memory store with attention-weighted retrieval."""

    SCHEMA_VERSION = 3
    EMBEDDING_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"

    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._encoder = None
        self._init_schema()

    @property
    def encoder(self):
        """Lazy-load the sentence-transformers model."""
        if self._encoder is None:
            try:
                from sentence_transformers import SentenceTransformer
                self._encoder = SentenceTransformer(self.EMBEDDING_MODEL)
            except ImportError:
                self._encoder = False  # Mark as unavailable
        return self._encoder if self._encoder is not False else None

    def _embed(self, text: str) -> bytes | None:
        """Encode text to embedding vector bytes, or None if unavailable."""
        enc = self.encoder
        if enc is None:
            return None
        vec = enc.encode(text, normalize_embeddings=True).tolist()
        return _encode_vector(vec)

    def _init_schema(self) -> None:
        """Initialize database schema."""
        cur = self.conn.cursor()

        cur.executescript("""
            CREATE TABLE IF NOT EXISTS schema_version (
                version INTEGER PRIMARY KEY
            );

            -- Core memory table
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                summary TEXT,
                role TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT,
                session_id TEXT,

                -- Scene context
                scene TEXT,
                project TEXT,

                -- Emotional tagging
                emotional_intensity REAL DEFAULT 0,
                emotion_type TEXT,
                emotion_evolution TEXT,

                -- Cognitive tagging
                cognitive_type TEXT DEFAULT 'routine',
                identity_impact INTEGER DEFAULT 0,
                belief_impact TEXT,

                -- Social relations
                persons TEXT,
                relationship_event TEXT,

                -- Survival / decay
                recall_count INTEGER DEFAULT 0,
                last_recalled_at TEXT,
                decay_weight REAL DEFAULT 1.0,
                is_amber INTEGER DEFAULT 0,

                -- Vector embedding
                embedding BLOB
            );

            -- Anchored knowledge (beliefs, facts, schedules)
            CREATE TABLE IF NOT EXISTS anchors (
                id TEXT PRIMARY KEY,
                anchor_type TEXT NOT NULL,
                name TEXT NOT NULL,
                content TEXT,
                strength REAL DEFAULT 5.0,
                source_file TEXT,
                expires_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT,
                reinforcement_count INTEGER DEFAULT 0
            );

            -- Social relationship graph
            CREATE TABLE IF NOT EXISTS relationships (
                person TEXT PRIMARY KEY,
                role TEXT,
                interaction_count INTEGER DEFAULT 0,
                last_interaction_at TEXT,
                emotional_valence REAL DEFAULT 0
            );

            -- Amber crystals (distilled peak memories)
            CREATE TABLE IF NOT EXISTS amber_crystals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                essence TEXT NOT NULL,
                source_memory_ids TEXT,
                emotional_peak REAL,
                cognitive_peak REAL,
                epoch TEXT,
                created_at TEXT NOT NULL
            );

            -- Memory cross-links (discovered during dream consolidation)
            CREATE TABLE IF NOT EXISTS memory_links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                link_type TEXT NOT NULL,
                similarity REAL DEFAULT 0,
                insight TEXT,
                created_at TEXT NOT NULL
            );

            -- Consolidation run logs
            CREATE TABLE IF NOT EXISTS consolidation_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_at TEXT NOT NULL,
                phase TEXT DEFAULT 'full',
                summary TEXT,
                stats TEXT
            );

            -- Indexes for efficient retrieval
            CREATE INDEX IF NOT EXISTS idx_memories_created ON memories(created_at);
            CREATE INDEX IF NOT EXISTS idx_memories_scene ON memories(scene);
            CREATE INDEX IF NOT EXISTS idx_memories_amber ON memories(is_amber);
            CREATE INDEX IF NOT EXISTS idx_memories_emotion ON memories(emotional_intensity);
            CREATE INDEX IF NOT EXISTS idx_memories_decay ON memories(decay_weight);
            CREATE INDEX IF NOT EXISTS idx_anchors_type ON anchors(anchor_type);
            CREATE INDEX IF NOT EXISTS idx_anchors_expires ON anchors(expires_at);
            CREATE INDEX IF NOT EXISTS idx_links_source ON memory_links(source_id);
            CREATE INDEX IF NOT EXISTS idx_links_target ON memory_links(target_id);
            CREATE INDEX IF NOT EXISTS idx_links_type ON memory_links(link_type);
        """)

        # Set schema version
        cur.execute("INSERT OR IGNORE INTO schema_version VALUES (?)", (self.SCHEMA_VERSION,))
        self.conn.commit()

        # Schema migration: add embedding column if missing
        cols = [row[1] for row in cur.execute("PRAGMA table_info(memories)").fetchall()]
        if "embedding" not in cols:
            cur.execute("ALTER TABLE memories ADD COLUMN embedding BLOB")
            self.conn.commit()

    # ─── Memory CRUD ─────────────────────────────────────────────

    def remember(
        self,
        content: str,
        role: str = "user",
        summary: str | None = None,
        session_id: str | None = None,
        scene: str | None = None,
        project: str | None = None,
        emotional_intensity: float = 0,
        emotion_type: str | None = None,
        cognitive_type: str = "routine",
        identity_impact: bool = False,
        belief_impact: str | None = None,
        persons: list[str] | None = None,
        relationship_event: str | None = None,
        is_amber: bool = False,
    ) -> int:
        """Store a new memory with optional tagging and auto-embedding."""
        now = datetime.now().isoformat()
        emb = self._embed(summary or content)
        cur = self.conn.execute(
            """INSERT INTO memories (
                content, summary, role, created_at, session_id,
                scene, project,
                emotional_intensity, emotion_type,
                cognitive_type, identity_impact, belief_impact,
                persons, relationship_event, is_amber, embedding
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                content, summary, role, now, session_id,
                scene, project,
                emotional_intensity, emotion_type,
                cognitive_type, int(identity_impact), belief_impact,
                json.dumps(persons) if persons else None,
                relationship_event, int(is_amber), emb,
            ),
        )
        self.conn.commit()
        return cur.lastrowid

    def recall_by_id(self, memory_id: int) -> dict | None:
        """Recall a specific memory and update recall stats (reconsolidation)."""
        row = self.conn.execute(
            "SELECT * FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        if not row:
            return None

        # Reconsolidation: update recall stats
        now = datetime.now().isoformat()
        self.conn.execute(
            """UPDATE memories
               SET recall_count = recall_count + 1,
                   last_recalled_at = ?,
                   decay_weight = MIN(decay_weight * 1.1, 1.0)
               WHERE id = ?""",
            (now, memory_id),
        )
        self.conn.commit()
        return dict(row)

    def recall(
        self,
        query: str | None = None,
        scene: str | None = None,
        project: str | None = None,
        persons: list[str] | None = None,
        belief: str | None = None,
        emotion_min: float = 0,
        days: int | None = None,
        include_amber: bool = True,
        limit: int = 10,
    ) -> list[dict]:
        """
        Multi-dimensional recall with semantic vector search.

        Combines structured filters with vector similarity for ranking.
        """
        conditions = []
        params: list[Any] = []

        if scene:
            conditions.append("scene = ?")
            params.append(scene)
        if project:
            conditions.append("project = ?")
            params.append(project)
        if persons:
            person_clauses = []
            for p in persons:
                person_clauses.append("persons LIKE ?")
                params.append(f"%{p}%")
            conditions.append(f"({' OR '.join(person_clauses)})")
        if belief:
            conditions.append("belief_impact = ?")
            params.append(belief)
        if emotion_min > 0:
            conditions.append("emotional_intensity >= ?")
            params.append(emotion_min)
        if days:
            cutoff = (datetime.now() - timedelta(days=days)).isoformat()
            conditions.append("created_at >= ?")
            params.append(cutoff)

        where = " AND ".join(conditions) if conditions else "1=1"

        # Fetch candidates (wider pool for vector re-ranking)
        fetch_limit = limit * 5 if (query and self.encoder) else limit
        sql = f"""
            SELECT *, rowid FROM memories
            WHERE {where}
            ORDER BY created_at DESC
            LIMIT ?
        """
        params.append(fetch_limit)
        rows = self.conn.execute(sql, params).fetchall()
        candidates = [dict(row) for row in rows]

        # Vector re-ranking if query provided and encoder available
        if query and self.encoder and candidates:
            query_emb = self.encoder.encode(query, normalize_embeddings=True).tolist()
            for c in candidates:
                # Semantic similarity
                if c.get("embedding"):
                    mem_vec = _decode_vector(c["embedding"])
                    c["_semantic"] = _cosine_sim(query_emb, mem_vec)
                else:
                    c["_semantic"] = 0.0

                # Multi-dimensional score
                c["_score"] = (
                    0.40 * c["_semantic"]
                    + 0.15 * (c.get("emotional_intensity", 0) / 10.0)
                    + 0.15 * (1.0 if c.get("is_amber") else 0.0)
                    + 0.10 * c.get("decay_weight", 1.0)
                    + 0.10 * (1.0 if c.get("belief_impact") else 0.0)
                    + 0.10 * (0.5 if (datetime.now() - datetime.fromisoformat(
                        c["created_at"])).days < 7 else 0.0)
                )

            candidates.sort(key=lambda x: x["_score"], reverse=True)
        elif not query:
            # No query: use structured scoring
            for c in candidates:
                c["_score"] = (
                    (2.0 if c.get("is_amber") else 0.0)
                    + (c.get("emotional_intensity", 0) / 10.0)
                    + c.get("decay_weight", 1.0)
                    + (0.5 if (datetime.now() - datetime.fromisoformat(
                        c["created_at"])).days < 7 else 0.0)
                )
            candidates.sort(key=lambda x: x["_score"], reverse=True)

        results = candidates[:limit]

        # Reconsolidate recalled memories
        now = datetime.now().isoformat()
        for r in results:
            self.conn.execute(
                """UPDATE memories
                   SET recall_count = recall_count + 1,
                       last_recalled_at = ?,
                       decay_weight = MIN(decay_weight * 1.05, 1.0)
                   WHERE id = ?""",
                (now, r["id"]),
            )
        if results:
            self.conn.commit()

        # Clean up internal scoring keys
        for r in results:
            r.pop("_score", None)
            r.pop("_semantic", None)
            r.pop("embedding", None)

        # Include amber crystals if requested
        if include_amber and not any(r.get("is_amber") for r in results):
            ambers = self.get_amber_memories(limit=3)
            existing_ids = {r["id"] for r in results}
            for a in ambers:
                a.pop("embedding", None)
                if a["id"] not in existing_ids:
                    results.insert(0, a)

        return results

    def get_amber_memories(self, limit: int = 5) -> list[dict]:
        """Get all amber crystal memories (never decay)."""
        rows = self.conn.execute(
            "SELECT * FROM memories WHERE is_amber = 1 ORDER BY emotional_intensity DESC LIMIT ?",
            (limit,),
        ).fetchall()
        results = [dict(r) for r in rows]
        for r in results:
            r.pop("embedding", None)
        return results

    def update_memory_tags(
        self,
        memory_id: int,
        emotional_intensity: float | None = None,
        emotion_type: str | None = None,
        cognitive_type: str | None = None,
        is_amber: bool | None = None,
        belief_impact: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Update tags on an existing memory (reconsolidation)."""
        updates = []
        params: list[Any] = []

        if emotional_intensity is not None:
            updates.append("emotional_intensity = ?")
            params.append(emotional_intensity)
        if emotion_type is not None:
            updates.append("emotion_type = ?")
            params.append(emotion_type)

            # Track emotion evolution
            row = self.conn.execute(
                "SELECT emotion_evolution FROM memories WHERE id = ?",
                (memory_id,),
            ).fetchone()
            evolution = json.loads(row["emotion_evolution"] or "[]") if row else []
            evolution.append({"at": datetime.now().strftime("%Y-%m"), "label": emotion_type})
            updates.append("emotion_evolution = ?")
            params.append(json.dumps(evolution))

        if cognitive_type is not None:
            updates.append("cognitive_type = ?")
            params.append(cognitive_type)
        if is_amber is not None:
            updates.append("is_amber = ?")
            params.append(int(is_amber))
        if belief_impact is not None:
            updates.append("belief_impact = ?")
            params.append(belief_impact)

        if updates:
            updates.append("updated_at = ?")
            params.append(datetime.now().isoformat())
            params.append(memory_id)
            self.conn.execute(
                f"UPDATE memories SET {', '.join(updates)} WHERE id = ?",
                params,
            )
            self.conn.commit()

    # ─── Anchors (beliefs, facts, schedules) ─────────────────────

    def set_anchor(
        self,
        anchor_id: str,
        anchor_type: str,
        name: str,
        content: str | None = None,
        strength: float = 5.0,
        source_file: str | None = None,
        expires_at: str | None = None,
    ) -> None:
        """Create or update an anchored knowledge item."""
        now = datetime.now().isoformat()
        self.conn.execute(
            """INSERT INTO anchors (id, anchor_type, name, content, strength,
                                    source_file, expires_at, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                   name = excluded.name,
                   content = excluded.content,
                   strength = excluded.strength,
                   source_file = excluded.source_file,
                   expires_at = excluded.expires_at,
                   updated_at = excluded.updated_at,
                   reinforcement_count = reinforcement_count + 1""",
            (anchor_id, anchor_type, name, content, strength,
             source_file, expires_at, now, now),
        )
        self.conn.commit()

    def get_anchors(self, anchor_type: str | None = None, active_only: bool = True) -> list[dict]:
        """Get anchored knowledge items."""
        conditions = []
        params: list[Any] = []

        if anchor_type:
            conditions.append("anchor_type = ?")
            params.append(anchor_type)
        if active_only:
            conditions.append("(expires_at IS NULL OR expires_at > ?)")
            params.append(datetime.now().isoformat())

        where = " AND ".join(conditions) if conditions else "1=1"
        rows = self.conn.execute(
            f"SELECT * FROM anchors WHERE {where} ORDER BY strength DESC", params
        ).fetchall()
        return [dict(r) for r in rows]

    def reinforce_anchor(self, anchor_id: str, strength_delta: float = 0.5) -> None:
        """Reinforce a belief/fact anchor (strengthen through use)."""
        self.conn.execute(
            """UPDATE anchors
               SET strength = MIN(strength + ?, 10.0),
                   reinforcement_count = reinforcement_count + 1,
                   updated_at = ?
               WHERE id = ?""",
            (strength_delta, datetime.now().isoformat(), anchor_id),
        )
        self.conn.commit()

    # ─── Relationships ───────────────────────────────────────────

    def update_relationship(
        self,
        person: str,
        role: str | None = None,
        emotional_valence: float | None = None,
    ) -> None:
        """Update a relationship in the social graph."""
        now = datetime.now().isoformat()
        self.conn.execute(
            """INSERT INTO relationships (person, role, interaction_count,
                                          last_interaction_at, emotional_valence)
               VALUES (?, ?, 1, ?, ?)
               ON CONFLICT(person) DO UPDATE SET
                   role = COALESCE(excluded.role, role),
                   interaction_count = interaction_count + 1,
                   last_interaction_at = excluded.last_interaction_at,
                   emotional_valence = COALESCE(excluded.emotional_valence, emotional_valence)""",
            (person, role, now, emotional_valence or 0),
        )
        self.conn.commit()

    def get_relationships(self) -> list[dict]:
        """Get all relationships sorted by interaction frequency."""
        rows = self.conn.execute(
            "SELECT * FROM relationships ORDER BY interaction_count DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    # ─── Amber Crystals ──────────────────────────────────────────

    def create_amber_crystal(
        self,
        title: str,
        essence: str,
        source_memory_ids: list[int] | None = None,
        emotional_peak: float = 0,
        cognitive_peak: float = 0,
        epoch: str | None = None,
    ) -> int:
        """Distill peak memories into an amber crystal."""
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            """INSERT INTO amber_crystals (title, essence, source_memory_ids,
                                           emotional_peak, cognitive_peak, epoch, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                title, essence,
                json.dumps(source_memory_ids) if source_memory_ids else None,
                emotional_peak, cognitive_peak, epoch, now,
            ),
        )

        # Mark source memories as amber
        if source_memory_ids:
            placeholders = ",".join("?" * len(source_memory_ids))
            self.conn.execute(
                f"UPDATE memories SET is_amber = 1 WHERE id IN ({placeholders})",
                source_memory_ids,
            )

        self.conn.commit()
        return cur.lastrowid

    def get_amber_crystals(self) -> list[dict]:
        """Get all distilled amber crystals."""
        rows = self.conn.execute(
            "SELECT * FROM amber_crystals ORDER BY created_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    # ─── Nightly Consolidation ───────────────────────────────────

    def decay_routine_memories(self, decay_factor: float = 0.95) -> int:
        """Decay routine memories (called by nightly consolidation)."""
        cur = self.conn.execute(
            """UPDATE memories
               SET decay_weight = decay_weight * ?
               WHERE emotional_intensity < 3
                 AND cognitive_type = 'routine'
                 AND is_amber = 0
                 AND decay_weight > 0.01""",
            (decay_factor,),
        )
        self.conn.commit()
        return cur.rowcount

    def cleanup_expired_anchors(self) -> int:
        """Remove expired schedule anchors."""
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            "DELETE FROM anchors WHERE expires_at IS NOT NULL AND expires_at < ?",
            (now,),
        )
        self.conn.commit()
        return cur.rowcount

    def get_today_memories(self) -> list[dict]:
        """Get all memories from today."""
        today = datetime.now().strftime("%Y-%m-%d")
        rows = self.conn.execute(
            "SELECT * FROM memories WHERE date(created_at) = ? ORDER BY created_at",
            (today,),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_stats(self) -> dict:
        """Get memory system statistics."""
        stats = {}
        stats["total_memories"] = self.conn.execute(
            "SELECT COUNT(*) FROM memories"
        ).fetchone()[0]
        stats["amber_memories"] = self.conn.execute(
            "SELECT COUNT(*) FROM memories WHERE is_amber = 1"
        ).fetchone()[0]
        stats["amber_crystals"] = self.conn.execute(
            "SELECT COUNT(*) FROM amber_crystals"
        ).fetchone()[0]
        stats["anchors"] = self.conn.execute(
            "SELECT COUNT(*) FROM anchors"
        ).fetchone()[0]
        stats["relationships"] = self.conn.execute(
            "SELECT COUNT(*) FROM relationships"
        ).fetchone()[0]
        stats["avg_decay"] = self.conn.execute(
            "SELECT AVG(decay_weight) FROM memories WHERE is_amber = 0"
        ).fetchone()[0] or 0
        return stats

    # ─── Context for Agent ───────────────────────────────────────

    def get_memory_context(self, max_tokens: int = 500) -> str:
        """
        Build memory context for agent system prompt.

        Includes: active anchors + recent high-value memories.
        """
        parts = []

        # Active belief anchors
        beliefs = self.get_anchors(anchor_type="belief")
        if beliefs:
            belief_lines = [f"- {b['name']}: {b['content'] or '(see source)'}" for b in beliefs[:5]]
            parts.append("### Core Beliefs\n" + "\n".join(belief_lines))

        # Active fact anchors
        facts = self.get_anchors(anchor_type="fact")
        if facts:
            fact_lines = [f"- {f['name']}: {f['content']}" for f in facts[:5]]
            parts.append("### Key Facts\n" + "\n".join(fact_lines))

        # Active schedule anchors
        schedules = self.get_anchors(anchor_type="schedule")
        if schedules:
            sched_lines = [f"- {s['name']}: {s['content']} (expires: {s['expires_at'] or 'never'})"
                           for s in schedules[:3]]
            parts.append("### Active Schedule\n" + "\n".join(sched_lines))

        # Recent high-value memories (last 3 days, emotion > 5)
        recent_important = self.recall(emotion_min=5, days=3, include_amber=False, limit=3)
        if recent_important:
            mem_lines = [f"- [{m['emotion_type'] or 'note'}] {m['summary'] or m['content'][:100]}"
                         for m in recent_important]
            parts.append("### Recent Important Memories\n" + "\n".join(mem_lines))

        return "\n\n".join(parts) if parts else ""

    # ─── Memory Links ─────────────────────────────────────────────

    def get_memory_by_id(self, memory_id: int) -> dict | None:
        """Get a memory by ID without triggering reconsolidation."""
        row = self.conn.execute(
            "SELECT * FROM memories WHERE id = ?", (memory_id,)
        ).fetchone()
        return dict(row) if row else None

    def add_memory_link(
        self,
        source_id: int,
        target_id: int,
        link_type: str,
        similarity: float = 0.0,
        insight: str | None = None,
    ) -> int:
        """Add a cross-link between two memories. Deduplicates."""
        existing = self.conn.execute(
            "SELECT id FROM memory_links WHERE source_id = ? AND target_id = ?",
            (source_id, target_id),
        ).fetchone()
        if existing:
            return existing["id"]
        now = datetime.now().isoformat()
        cur = self.conn.execute(
            """INSERT INTO memory_links
               (source_id, target_id, link_type, similarity, insight, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (source_id, target_id, link_type, similarity, insight, now),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_memory_links(self, memory_id: int, limit: int = 20) -> list[dict]:
        """Get all links involving a memory (both directions)."""
        rows = self.conn.execute(
            """SELECT * FROM memory_links
               WHERE source_id = ? OR target_id = ?
               ORDER BY similarity DESC LIMIT ?""",
            (memory_id, memory_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def get_embedded_memories(
        self, exclude_today: bool = False, limit: int = 200,
    ) -> list[dict]:
        """Get memories that have vector embeddings."""
        conditions = ["embedding IS NOT NULL"]
        params: list[Any] = []
        if exclude_today:
            today = datetime.now().strftime("%Y-%m-%d")
            conditions.append("date(created_at) != ?")
            params.append(today)
        where = " AND ".join(conditions)
        params.append(limit)
        rows = self.conn.execute(
            f"SELECT * FROM memories WHERE {where} ORDER BY created_at DESC LIMIT ?",
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    # ─── Consolidation Logs ───────────────────────────────────────

    def log_consolidation(
        self, summary: str, stats: str | None = None, phase: str = "full",
    ) -> None:
        """Log a consolidation run."""
        now = datetime.now().isoformat()
        self.conn.execute(
            "INSERT INTO consolidation_logs (run_at, phase, summary, stats) VALUES (?, ?, ?, ?)",
            (now, phase, summary, stats),
        )
        self.conn.commit()

    def get_consolidation_logs(self, limit: int = 7) -> list[dict]:
        """Get recent consolidation logs."""
        rows = self.conn.execute(
            "SELECT * FROM consolidation_logs ORDER BY run_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        """Close the database connection."""
        self.conn.close()
