"""
Output writers:
  - TRANSCRIPT_OPENING.md        — Mayor's opening statement
  - TRANSCRIPT_R1.md … R3.md    — one file per round
  - TRANSCRIPT_VERDICT.md        — final scores + Mayor's verdict
  - SCORING_AUDIT.json
  - CITATIONS.md
  - INNER_MONOLOGUE.md
"""
import json
from collections import defaultdict
from pathlib import Path
from src.state import DebateState, HumanityEvent


OUTPUT_DIR = Path(__file__).parent.parent / "output"

ROUND_NAMES = {
    1: "Opening Statements — Fiscal Impact & Labor Markets",
    2: "Infrastructure & Utility Impact",
    3: "Rebuttals & Closing",
}


def write_transcript(state: DebateState) -> list[Path]:
    """Write per-round transcript files plus opening and verdict files."""
    OUTPUT_DIR.mkdir(exist_ok=True)
    paths = []

    # Group entries by turn
    by_turn: dict[int, list[dict]] = defaultdict(list)
    for entry in state.transcript:
        by_turn[entry["turn"]].append(entry)

    def render_entries(entries: list[dict]) -> list[str]:
        lines = []
        for entry in entries:
            lines += [f"### {entry['role']}", "", entry["content"], "", "---", ""]
        return lines

    # ── Opening (turn 0) ─────────────────────────────────────────────────────
    if 0 in by_turn:
        path = OUTPUT_DIR / "TRANSCRIPT_OPENING.md"
        lines = [
            "# Rural Rivalry: Hyperscale Data Center vs. Buc-ee's Travel Center",
            f"## Opening Statement — {state.started_at[:10]}",
            "", "---", "",
        ]
        lines += render_entries(by_turn[0])
        path.write_text("\n".join(lines))
        paths.append(path)

    # ── Per-round files (turns 1+) ────────────────────────────────────────────
    for turn in sorted(k for k in by_turn if k > 0):
        round_name = ROUND_NAMES.get(turn, f"Round {turn}")
        path = OUTPUT_DIR / f"TRANSCRIPT_R{turn}.md"
        # Per-round score snapshot
        tech_pts = sum(e.points for e in state.scoring_events if e.turn == turn and e.agent == "tech_advocate")
        comm_pts = sum(e.points for e in state.scoring_events if e.turn == turn and e.agent == "commercial_advocate")
        tech_total = sum(e.points for e in state.scoring_events if e.turn <= turn and e.agent == "tech_advocate")
        comm_total = sum(e.points for e in state.scoring_events if e.turn <= turn and e.agent == "commercial_advocate")
        lines = [
            f"# Round {turn}: {round_name}",
            f"## Rural Rivalry — {state.started_at[:10]}",
            "", "---", "",
            "**Score this round:**",
            f"| Tech Advocate | Commercial Advocate |",
            f"|:---:|:---:|",
            f"| {tech_pts:+d} pts | {comm_pts:+d} pts |",
            "",
            "**Running totals after this round:**",
            f"| Tech Advocate | Commercial Advocate |",
            f"|:---:|:---:|",
            f"| {tech_total} pts | {comm_total} pts |",
            "", "---", "",
        ]
        lines += render_entries(by_turn[turn])
        path.write_text("\n".join(lines))
        paths.append(path)

    # ── Verdict file ──────────────────────────────────────────────────────────
    path = OUTPUT_DIR / "TRANSCRIPT_VERDICT.md"
    winner = max(state.scores, key=state.scores.get)
    winner_label = "Tech Advocate (Data Center)" if winner == "tech_advocate" else "Commercial Advocate (Buc-ee's)"
    lines = [
        "# Final Verdict — Rural Rivalry",
        f"## {state.started_at[:10]}",
        "", "---", "",
        "## Final Scores",
        "",
        "| Debater | Final Score |",
        "|---------|-------------|",
        f"| Tech Advocate (Data Center) | {state.scores['tech_advocate']} pts |",
        f"| Commercial Advocate (Buc-ee's) | {state.scores['commercial_advocate']} pts |",
        "",
        f"**Winner: {winner_label}**",
        "", "---", "",
    ]
    lines += _build_scoring_breakdown(state)
    lines += ["", "---", ""]
    # Append verdict entry if present
    verdict_entries = [e for e in state.transcript if "VERDICT" in e.get("role", "").upper()]
    if verdict_entries:
        lines += render_entries(verdict_entries)
    path.write_text("\n".join(lines))
    paths.append(path)

    return paths


def write_scoring_audit(state: DebateState) -> Path:
    """Write the structured scoring audit JSON."""
    path = OUTPUT_DIR / "SCORING_AUDIT.json"

    audit = {
        "debate_started": state.started_at,
        "total_rounds": state.turn,
        "final_scores": state.scores,
        "winner": max(state.scores, key=state.scores.get),
        "scoring_events": [
            {
                "turn": e.turn,
                "agent": e.agent,
                "event_type": e.event_type,
                "points": e.points,
                "claim": e.claim,
                "source_url": e.source_url,
                "source_status": e.source_status,
                "reasoning": e.reasoning,
            }
            for e in state.scoring_events
        ],
        "score_progression": _build_score_progression(state),
        "search_telemetry": state.search_telemetry,
        "backfill_log": state.backfill_log,
        "per_turn_summary": _build_per_turn_summary(state),
    }

    audit["humanity_events"] = [
        {
            "turn": e.turn, "agent": e.agent,
            "empathy": e.empathy,
            "community_authenticity": e.community_authenticity,
            "ethical_honesty": e.ethical_honesty,
            "lived_experience": e.lived_experience,
            "normalized_contribution": e.normalized_contribution,
        }
        for e in state.humanity_events
    ]

    path.write_text(json.dumps(audit, indent=2))
    return path


def write_inner_monologue(state: DebateState) -> Path:
    """Write the INNER_MONOLOGUE.md research artifact."""
    path = OUTPUT_DIR / "INNER_MONOLOGUE.md"

    lines = [
        "# Inner Monologue Log — Rural Rivalry Debate",
        f"## AI Experiment Artifact — {state.started_at[:10]}",
        "",
        "This file records each debater's private 4-phase deliberation before public submission.",
        "",
        "---",
        "",
    ]

    for entry in state.monologue_log:
        agent_label = entry["agent"].replace("_", " ").title()
        lines.extend([
            f"## Turn {entry['turn']} — {agent_label} (Score Before Turn: {entry['score_before_turn']})",
            "",
            "### Strategic Assessment",
            "",
            entry["strategic_assessment"],
            "",
            "### Draft Thesis",
            "",
            entry["draft_thesis"],
            "",
            "### Critic Feedback",
            "",
            entry["critic_feedback"],
            "",
            "### Hardened Thesis (Submitted to Public Floor)",
            "",
            entry["hardened_thesis"],
            "",
            "### Decision Summary",
            "",
            f"- Claims dropped in self-review: {entry.get('claims_dropped', 0)}",
            "",
            "---",
            "",
        ])

    path.write_text("\n".join(lines))
    return path


def write_citations(state: DebateState) -> Path:
    """Write the citations bibliography."""
    path = OUTPUT_DIR / "CITATIONS.md"

    verified = [c for c in state.citations.values() if c.status == "VERIFIED"]
    rejected = [c for c in state.citations.values() if c.status == "REJECTED"]
    unverified = [c for c in state.citations.values() if c.status == "UNVERIFIED"]

    lines = [
        "# Citation Bibliography — Rural Rivalry Debate",
        "",
        f"Total citations: {len(state.citations)} | "
        f"Verified: {len(verified)} | "
        f"Rejected: {len(rejected)} | "
        f"Unverified: {len(unverified)}",
        "",
        "---",
        "",
        "## [VERIFIED] Sources",
        "",
    ]

    for c in verified:
        lines.append(f"- **[VERIFIED]** {c.url}")
        lines.append(f"  - Claimed by: {c.claimed_by}")
        lines.append("")

    lines.extend(["## [REJECTED] Sources — Hallucinations / Dead Links", ""])
    for c in rejected:
        lines.append(f"- **[REJECTED]** {c.url}")
        lines.append(f"  - Claimed by: {c.claimed_by}")
        if c.rejection_reason:
            lines.append(f"  - Reason: {c.rejection_reason}")
        lines.append("")

    lines.extend(["## [UNVERIFIED] Sources", ""])
    for c in unverified:
        lines.append(f"- **[UNVERIFIED]** {c.url}")
        lines.append(f"  - Claimed by: {c.claimed_by}")
        lines.append("")

    path.write_text("\n".join(lines))
    return path


def write_humanity_report(state: DebateState) -> Path:
    """Write HUMANITY_SCORES.md with per-round per-advocate breakdown."""
    path = OUTPUT_DIR / "HUMANITY_SCORES.md"

    lines = [
        "# Humanity Scores — Rural Rivalry Debate",
        f"## {state.started_at[:10]}",
        "",
        "Humanity Reviewer evaluates 4 dimensions: Empathy (E), Community Authenticity (CA),",
        "Ethical Honesty (EH), Lived Experience (LE). Max 40 raw / +20 normalized pts per turn.",
        "",
        "---",
        "",
        "| Round | Debater | E | CA | EH | LE | Raw | Normalized |",
        "|-------|---------|---|----|----|----|----|------------|",
    ]

    for e in state.humanity_events:
        debater = "Tech Advocate" if e.agent == "tech_advocate" else "Commercial Advocate"
        lines.append(
            f"| {e.turn} | {debater} | {e.empathy} | {e.community_authenticity} | "
            f"{e.ethical_honesty} | {e.lived_experience} | {e.raw_total}/40 | +{e.normalized_contribution} pts |"
        )

    lines += ["", "---", ""]

    # Per-advocate totals
    for agent_key, label in [("tech_advocate", "Tech Advocate"), ("commercial_advocate", "Commercial Advocate")]:
        events = [e for e in state.humanity_events if e.agent == agent_key]
        if events:
            total_raw = sum(e.raw_total for e in events)
            total_norm = sum(e.normalized_contribution for e in events)
            lines.append(f"**{label} humanity total:** {total_raw} raw pts → +{total_norm} normalized pts")

    path.write_text("\n".join(lines))
    return path


def _build_scoring_breakdown(state: DebateState) -> list[str]:
    """Generate markdown scoring breakdown table for verdict."""
    # Only include rounds that have actual data in at least one dimension
    scoring_turns = {e.turn for e in state.scoring_events}
    humanity_turns = {e.turn for e in state.humanity_events}
    rounds = sorted(scoring_turns | humanity_turns)

    lines = [
        "## Scoring Breakdown",
        "",
        "### Factual Score (Inquisitor)",
        "",
        "| Round | Tech Advocate | Commercial Advocate |",
        "|-------|--------------|---------------------|",
    ]

    for r in rounds:
        tech_f = sum(e.points for e in state.scoring_events if e.turn == r and e.agent == "tech_advocate")
        comm_f = sum(e.points for e in state.scoring_events if e.turn == r and e.agent == "commercial_advocate")
        lines.append(f"| {r} | {tech_f:+d} pts | {comm_f:+d} pts |")

    lines += [
        "",
        "### Humanity Score (Humanity Reviewer)",
        "",
        "| Round | Tech E/CA/EH/LE | Tech Pts | Commercial E/CA/EH/LE | Commercial Pts |",
        "|-------|----------------|----------|----------------------|----------------|",
    ]

    for r in rounds:
        t_events = [e for e in state.humanity_events if e.turn == r and e.agent == "tech_advocate"]
        c_events = [e for e in state.humanity_events if e.turn == r and e.agent == "commercial_advocate"]
        t_str = f"{t_events[-1].empathy}/{t_events[-1].community_authenticity}/{t_events[-1].ethical_honesty}/{t_events[-1].lived_experience}" if t_events else "—"
        c_str = f"{c_events[-1].empathy}/{c_events[-1].community_authenticity}/{c_events[-1].ethical_honesty}/{c_events[-1].lived_experience}" if c_events else "—"
        t_pts = f"+{t_events[-1].normalized_contribution} pts" if t_events else "—"
        c_pts = f"+{c_events[-1].normalized_contribution} pts" if c_events else "—"
        lines.append(f"| {r} | {t_str} | {t_pts} | {c_str} | {c_pts} |")

    return lines


def _build_score_progression(state: DebateState) -> list[dict]:
    """Build a turn-by-turn score progression for the audit."""
    progression = []
    running = {"tech_advocate": 0, "commercial_advocate": 0}

    by_turn: dict[int, list] = {}
    for event in state.scoring_events:
        by_turn.setdefault(event.turn, []).append(event)

    for turn in sorted(by_turn.keys()):
        for event in by_turn[turn]:
            if event.agent in running:
                running[event.agent] += event.points
        progression.append({
            "after_turn": turn,
            "scores": dict(running),
        })

    return progression


def _build_per_turn_summary(state: DebateState) -> list[dict]:
    """Build per-turn summary combining scoring, monologue, and telemetry."""
    turns: dict[int, dict] = {}

    # Collect scoring events by turn and agent
    for event in state.scoring_events:
        t = event.turn
        if t not in turns:
            turns[t] = {}
        agent = event.agent
        if agent not in turns[t]:
            turns[t][agent] = {"net_points_this_turn": 0}
        turns[t][agent]["net_points_this_turn"] += event.points

    # Overlay monologue data
    for entry in state.monologue_log:
        t = entry["turn"]
        agent = entry["agent"]
        if t not in turns:
            turns[t] = {}
        if agent not in turns[t]:
            turns[t][agent] = {"net_points_this_turn": 0}
        turns[t][agent]["score_before"] = entry["score_before_turn"]
        turns[t][agent]["monologue_summary"] = entry["strategic_assessment"][:200]
        turns[t][agent]["claims_dropped"] = entry.get("claims_dropped", 0)

    # Overlay search telemetry per agent (inquisitor queries accumulated; advocate entries recorded)
    for agent_key, tele_list in state.search_telemetry.items():
        for tele in tele_list:
            t = tele["turn"]
            if t not in turns:
                turns[t] = {}
            if agent_key == "inquisitor":
                # Accumulate inquisitor queries at turn level (two audits per turn)
                turns[t].setdefault("inquisitor_queries", 0)
                turns[t]["inquisitor_queries"] += tele["queries_performed"]
            else:
                # Nest advocate queries under their agent key per the spec
                if agent_key not in turns[t]:
                    turns[t][agent_key] = {"net_points_this_turn": 0}
                turns[t][agent_key]["queries_performed"] = tele["queries_performed"]

    # Overlay backfill log
    for bf in state.backfill_log:
        t = bf["turn"]
        agent = bf["agent"]
        if t not in turns:
            turns[t] = {}
        if agent not in turns[t]:
            turns[t][agent] = {"net_points_this_turn": 0}
        turns[t][agent]["backfill_attempted"] = bf["attempted"]
        turns[t][agent]["backfill_succeeded"] = bf["succeeded"]

    return [{"turn": t, **data} for t, data in sorted(turns.items())]


def write_all_outputs(state: DebateState) -> dict[str, Path]:
    """Write all output files and return their paths."""
    OUTPUT_DIR.mkdir(exist_ok=True)

    transcript_paths = write_transcript(state)
    audit_path = write_scoring_audit(state)
    citations_path = write_citations(state)
    monologue_path = write_inner_monologue(state)
    humanity_path = write_humanity_report(state)

    for p in transcript_paths:
        print(f"✓ {p.name:<35} → {p}")
    print(f"✓ SCORING_AUDIT.json                → {audit_path}")
    print(f"✓ CITATIONS.md                      → {citations_path}")
    print(f"✓ INNER_MONOLOGUE.md                → {monologue_path}")
    print(f"✓ HUMANITY_SCORES.md                → {humanity_path}")

    return {
        "transcripts": transcript_paths,
        "audit": audit_path,
        "citations": citations_path,
        "monologue": monologue_path,
        "humanity": humanity_path,
    }
