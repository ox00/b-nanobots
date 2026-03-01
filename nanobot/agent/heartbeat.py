"""
Heartbeat — Nightly memory consolidation engine for the Memory Maze.

Three phases mirror human sleep memory processing:

1. Dusk (黄昏整理): Decay routine memories, cleanup expired anchors
2. Dream (梦境处理): Cross-link memories across boundaries, discover
   resonance chains, distill amber crystals, reinforce beliefs
3. Dawn (晨间觉醒): Generate morning brief with insights

The Dream phase implements what A experienced in meditation and dreams:
memories that seem unrelated surface unexpected connections when the
"conscious" filter is relaxed. The resonance chain mechanism finds
indirect paths (A→B→C) that direct recall would miss — like sutras
connecting up one sentence at a time in a dream state.

Memory decay is in the ACTIVE memory zone (decay_weight). Raw content
stays in SQLite storage forever — just like human memory where the trace
remains but accessibility fades, until a dream or meditation pulls it
back to conscious awareness.

Usage:
    # As agent tool: call "heartbeat" tool
    # As script: python -m nanobot.agent.heartbeat [workspace_path]
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from nanobot.agent.memory_db import MemoryDB, _decode_vector, _cosine_sim


@dataclass
class DreamInsight:
    """A connection discovered during dream processing."""

    source_id: int
    target_id: int
    similarity: float
    insight_type: str  # cross_scene, cross_time, cross_project, resonance_chain
    description: str


@dataclass
class ConsolidationReport:
    """Results of a full consolidation cycle."""

    run_at: str = ""

    # Dusk
    memories_decayed: int = 0
    anchors_expired: int = 0

    # Dream
    cross_links_found: int = 0
    dream_insights: list[DreamInsight] = field(default_factory=list)
    resonance_chains: list[str] = field(default_factory=list)
    ambers_distilled: int = 0
    beliefs_reinforced: list[str] = field(default_factory=list)

    # Dawn
    morning_brief: str = ""

    def to_markdown(self) -> str:
        lines = [
            f"# Heartbeat Report — {self.run_at[:10]}",
            "",
            "## Dusk 黄昏整理",
            f"- Routine memories decayed: {self.memories_decayed}",
            f"- Expired anchors cleaned: {self.anchors_expired}",
            "",
            "## Dream 梦境处理",
            f"- Cross-links discovered: {self.cross_links_found}",
            f"- Amber crystals distilled: {self.ambers_distilled}",
        ]

        if self.dream_insights:
            lines.append("")
            lines.append("### Dream Insights")
            for ins in self.dream_insights[:10]:
                lines.append(
                    f"- [{ins.insight_type}] (sim={ins.similarity:.2f}) "
                    f"{ins.description}"
                )

        if self.resonance_chains:
            lines.append("")
            lines.append("### Resonance Chains 共振链")
            for chain in self.resonance_chains[:5]:
                lines.append(f"- {chain}")

        if self.beliefs_reinforced:
            lines.append(
                f"\nBeliefs reinforced: {', '.join(self.beliefs_reinforced)}"
            )

        lines.extend(["", "## Dawn 晨间觉醒", "", self.morning_brief])
        return "\n".join(lines)


class Heartbeat:
    """
    Nightly memory consolidation engine.

    Models the human sleep cycle for memory processing:
    - Dusk: decay unimportant, cleanup expired
    - Dream: cross-link, pattern-find, distill peaks, reinforce beliefs
    - Dawn: synthesize into morning brief
    """

    CROSS_LINK_THRESHOLD = 0.60   # High-confidence cross-link
    INSIGHT_THRESHOLD = 0.50      # Minimum for any cross-boundary link
    AMBER_EMOTION_THRESHOLD = 7   # Auto-amber emotion level
    AMBER_COGNITIVE_TYPES = frozenset({"epiphany", "decision"})
    RESONANCE_CHAIN_THRESHOLD = 0.45  # Indirect link threshold (lower = more discovery)
    MAX_CHAINS_PER_MEMORY = 5     # Prevent runaway chain search

    def __init__(self, db: MemoryDB):
        self.db = db

    def run(self) -> ConsolidationReport:
        """Execute the full consolidation pipeline."""
        report = ConsolidationReport(run_at=datetime.now().isoformat())

        self._phase_dusk(report)
        self._phase_dream(report)
        self._phase_dawn(report)
        self._save(report)

        return report

    # ─── Phase 1: Dusk ────────────────────────────────────────────

    def _phase_dusk(self, report: ConsolidationReport) -> None:
        """Decay routine memories, cleanup expired anchors."""
        report.memories_decayed = self.db.decay_routine_memories()
        report.anchors_expired = self.db.cleanup_expired_anchors()

    # ─── Phase 2: Dream ───────────────────────────────────────────

    def _phase_dream(self, report: ConsolidationReport) -> None:
        """Deep processing: cross-link, chain-find, distill, reinforce."""
        today = self.db.get_today_memories()
        if not today:
            return

        self._cross_link(today, report)
        self._find_resonance_chains(today, report)
        self._distill_ambers(today, report)
        self._check_beliefs(today, report)

    def _cross_link(
        self, today: list[dict], report: ConsolidationReport
    ) -> None:
        """Find semantic connections between today's memories and history.

        Like REM sleep scanning the day's experiences against the full
        memory store, looking for patterns that the waking mind missed.
        """
        if not self.db.encoder:
            return

        historical = self.db.get_embedded_memories(
            exclude_today=True, limit=200
        )
        if not historical:
            return

        for t_mem in today:
            t_emb = t_mem.get("embedding")
            if not t_emb:
                continue
            t_vec = _decode_vector(t_emb)
            t_scene = t_mem.get("scene")
            t_project = t_mem.get("project")
            t_date = t_mem.get("created_at", "")[:10]

            for h_mem in historical:
                h_emb = h_mem.get("embedding")
                if not h_emb:
                    continue

                sim = _cosine_sim(t_vec, _decode_vector(h_emb))
                if sim < self.INSIGHT_THRESHOLD:
                    continue

                # Classify what boundary this crosses
                h_scene = h_mem.get("scene")
                h_project = h_mem.get("project")
                h_date = h_mem.get("created_at", "")[:10]

                insight_type = self._classify_crossing(
                    t_scene, t_project, t_date,
                    h_scene, h_project, h_date,
                )

                if not insight_type:
                    # Same context — only record very high similarity
                    if sim >= self.CROSS_LINK_THRESHOLD:
                        self.db.add_memory_link(
                            t_mem["id"], h_mem["id"], "semantic", sim,
                        )
                        report.cross_links_found += 1
                    continue

                # Cross-boundary link
                self.db.add_memory_link(
                    t_mem["id"], h_mem["id"], insight_type, sim,
                )
                report.cross_links_found += 1

                # High similarity cross-boundary = dream insight
                if sim >= self.CROSS_LINK_THRESHOLD:
                    t_sum = t_mem.get("summary") or t_mem["content"][:80]
                    h_sum = h_mem.get("summary") or h_mem["content"][:80]
                    report.dream_insights.append(DreamInsight(
                        source_id=t_mem["id"],
                        target_id=h_mem["id"],
                        similarity=sim,
                        insight_type=insight_type,
                        description=f"'{t_sum}' <-> '{h_sum}'",
                    ))

    @staticmethod
    def _classify_crossing(
        t_scene, t_project, t_date,
        h_scene, h_project, h_date,
    ) -> str | None:
        """Determine what boundary a memory pair crosses."""
        if t_scene and h_scene and t_scene != h_scene:
            return "cross_scene"
        if t_project and h_project and t_project != h_project:
            return "cross_project"
        try:
            if t_date and h_date:
                days = abs(
                    (datetime.fromisoformat(t_date)
                     - datetime.fromisoformat(h_date)).days
                )
                if days > 30:
                    return "cross_time"
        except (ValueError, TypeError):
            pass
        return None

    def _find_resonance_chains(
        self, today: list[dict], report: ConsolidationReport
    ) -> None:
        """
        Discover indirect resonance chains: A -> B -> C.

        When today's memory A links to historical B, and B has existing
        links to C (from previous consolidations), check if A also
        resonates with C.

        This is the computational model of A's dream experience:
        individual sutras that seemed unrelated suddenly connecting into
        a coherent chain. The waking mind follows direct paths; the
        dreaming mind follows associative chains.
        """
        if not self.db.encoder:
            return

        for t_mem in today:
            t_emb = t_mem.get("embedding")
            if not t_emb:
                continue
            t_vec = _decode_vector(t_emb)
            chains_found = 0

            # Get A's direct links (just created in _cross_link)
            a_links = self.db.get_memory_links(t_mem["id"])
            if not a_links:
                continue

            for a_link in a_links:
                if chains_found >= self.MAX_CHAINS_PER_MEMORY:
                    break

                # B = the other end of A's link
                b_id = (
                    a_link["target_id"]
                    if a_link["source_id"] == t_mem["id"]
                    else a_link["source_id"]
                )

                # Get B's existing links (from previous consolidation runs)
                b_links = self.db.get_memory_links(b_id, limit=10)
                for b_link in b_links:
                    if chains_found >= self.MAX_CHAINS_PER_MEMORY:
                        break

                    c_id = (
                        b_link["target_id"]
                        if b_link["source_id"] == b_id
                        else b_link["source_id"]
                    )
                    if c_id == t_mem["id"]:
                        continue  # No self-loops

                    # Fetch C without reconsolidation
                    c_mem = self.db.get_memory_by_id(c_id)
                    if not c_mem or not c_mem.get("embedding"):
                        continue

                    c_vec = _decode_vector(c_mem["embedding"])
                    ac_sim = _cosine_sim(t_vec, c_vec)

                    if ac_sim >= self.RESONANCE_CHAIN_THRESHOLD:
                        # Found: A -> B -> C
                        a_sum = t_mem.get("summary") or t_mem["content"][:60]
                        b_mem = self.db.get_memory_by_id(b_id)
                        b_sum = (
                            (b_mem.get("summary") or b_mem["content"][:60])
                            if b_mem
                            else f"mem#{b_id}"
                        )
                        c_sum = c_mem.get("summary") or c_mem["content"][:60]

                        chain_desc = (
                            f"{a_sum} -> {b_sum} -> {c_sum} "
                            f"(indirect sim={ac_sim:.2f})"
                        )
                        report.resonance_chains.append(chain_desc)

                        # Store the indirect link
                        self.db.add_memory_link(
                            t_mem["id"], c_id, "resonance_chain", ac_sim,
                            insight=f"via mem#{b_id}",
                        )
                        chains_found += 1

    def _distill_ambers(
        self, today: list[dict], report: ConsolidationReport
    ) -> None:
        """Identify peak memories and distill into amber crystals.

        High emotional intensity or epiphany/decision cognitive events
        are automatically crystallized — they never decay.
        """
        peaks = [
            m for m in today
            if (
                m.get("emotional_intensity", 0) >= self.AMBER_EMOTION_THRESHOLD
                or m.get("cognitive_type", "routine") in self.AMBER_COGNITIVE_TYPES
            )
            and not m.get("is_amber")
        ]
        if not peaks:
            return

        source_ids = [m["id"] for m in peaks]
        essences = [
            m.get("summary") or m["content"][:120] for m in peaks
        ]
        max_emotion = max(
            (m.get("emotional_intensity", 0) for m in peaks), default=0
        )

        self.db.create_amber_crystal(
            title=f"Day {datetime.now().strftime('%Y-%m-%d')} Peaks",
            essence=" | ".join(essences),
            source_memory_ids=source_ids,
            emotional_peak=max_emotion,
            cognitive_peak=max_emotion,
        )
        report.ambers_distilled = len(peaks)

    def _check_beliefs(
        self, today: list[dict], report: ConsolidationReport
    ) -> None:
        """Check if today's memories reinforce belief anchors.

        When a memory resonates with a core belief, the belief is
        reinforced (strength increases) and the memory is tagged with
        belief_impact. Over time, frequently reinforced beliefs become
        the strongest anchors in the system.
        """
        if not self.db.encoder:
            return

        beliefs = self.db.get_anchors(anchor_type="belief")
        if not beliefs:
            return

        for belief in beliefs:
            content = belief.get("content")
            if not content:
                continue

            b_emb = self.db._embed(content)
            if not b_emb:
                continue
            b_vec = _decode_vector(b_emb)

            for mem in today:
                m_emb = mem.get("embedding")
                if not m_emb:
                    continue

                sim = _cosine_sim(b_vec, _decode_vector(m_emb))
                if sim >= 0.50:
                    self.db.reinforce_anchor(belief["id"], strength_delta=0.2)
                    if belief["name"] not in report.beliefs_reinforced:
                        report.beliefs_reinforced.append(belief["name"])
                    if not mem.get("belief_impact"):
                        self.db.update_memory_tags(
                            memory_id=mem["id"],
                            belief_impact=belief["id"],
                        )

    # ─── Phase 3: Dawn ────────────────────────────────────────────

    def _phase_dawn(self, report: ConsolidationReport) -> None:
        """Generate morning brief from consolidation results."""
        parts: list[str] = []

        # System stats
        stats = self.db.get_stats()
        parts.append(
            f"Memory Maze: {stats['total_memories']} memories "
            f"({stats['amber_memories']} amber), "
            f"{stats['anchors']} anchors, "
            f"avg decay={stats['avg_decay']:.2f}"
        )

        # Today's key moments
        today = self.db.get_today_memories()
        high = [m for m in today if m.get("emotional_intensity", 0) >= 5]
        if high:
            parts.append("\nKey moments today:")
            for m in high[:5]:
                s = m.get("summary") or m["content"][:100]
                e = m.get("emotion_type", "")
                parts.append(f"  - [{e}] {s}")

        # Dream insights
        if report.dream_insights:
            parts.append(f"\nDream insights ({len(report.dream_insights)}):")
            for ins in report.dream_insights[:5]:
                parts.append(f"  - [{ins.insight_type}] {ins.description}")

        # Resonance chains
        if report.resonance_chains:
            parts.append(
                f"\nResonance chains ({len(report.resonance_chains)}):"
            )
            for chain in report.resonance_chains[:3]:
                parts.append(f"  - {chain}")

        # Active schedules
        schedules = self.db.get_anchors(anchor_type="schedule")
        if schedules:
            parts.append("\nActive schedules:")
            for s in schedules[:5]:
                parts.append(f"  - {s['name']}: {s.get('content', '')}")

        # Beliefs
        if report.beliefs_reinforced:
            parts.append(
                f"\nBeliefs reinforced: {', '.join(report.beliefs_reinforced)}"
            )

        report.morning_brief = "\n".join(parts)

    # ─── Persistence ──────────────────────────────────────────────

    def _save(self, report: ConsolidationReport) -> None:
        """Persist consolidation results."""
        self.db.log_consolidation(
            summary=report.morning_brief,
            stats=json.dumps({
                "decayed": report.memories_decayed,
                "expired": report.anchors_expired,
                "cross_links": report.cross_links_found,
                "insights": len(report.dream_insights),
                "chains": len(report.resonance_chains),
                "ambers": report.ambers_distilled,
                "beliefs": report.beliefs_reinforced,
            }),
        )


# ─── CLI entry point ─────────────────────────────────────────────

def main():
    """Run consolidation from command line."""
    import sys

    workspace = (
        Path(sys.argv[1])
        if len(sys.argv) > 1
        else Path.home() / ".nanobot" / "workspace"
    )
    db_path = workspace / "memory" / "memory_maze.db"

    if not db_path.exists():
        print(f"No memory database at {db_path}")
        sys.exit(1)

    db = MemoryDB(db_path)
    heartbeat = Heartbeat(db)
    report = heartbeat.run()
    print(report.to_markdown())
    db.close()


if __name__ == "__main__":
    main()
