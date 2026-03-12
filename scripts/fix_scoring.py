"""
Fix the scoring data for the dc-vs-bucees debate run.

Root cause: The Inquisitor's Round 3 audit wrote all 29 claim events with
agent='tech_advocate', then duplicated all 29 as 'commercial_advocate'.
Events 0-9 are genuinely tech claims (+25), events 10-28 are commercial claims
mislabeled as tech (+180), and events 29-57 are a full duplicate of 0-28.

R1 and R2 scoring_events are entirely absent from the JSON (the engine saved
state.scores correctly but never serialized the events for those rounds).

Fix strategy:
  1. Parse R1/R2 events from the authoritative inquisitor ruling .md files
  2. Fix R3: keep events 0-9 (tech), relabel 10-28 to commercial, drop 29-57
  3. Recompute score_progression, final_scores, per_turn_summary from clean data
  4. Rewrite SCORING_AUDIT.json
  5. Rewrite TRANSCRIPT_R1/R2/R3.md headers and TRANSCRIPT_VERDICT.md scoring table
"""

import json
import re
import copy
from pathlib import Path

OUTPUT_DIR = Path("output")
AUDIT_PATH = OUTPUT_DIR / "SCORING_AUDIT.json"


# ── Parse events from a ruling file ──────────────────────────────────────────

def parse_ruling_events(path: Path, turn: int) -> list[dict]:
    text = path.read_text()
    events = []

    tech_match = re.search(
        r"## TECH ADVOCATE AUDIT.*?(?=## COMMERCIAL ADVOCATE AUDIT)", text, re.DOTALL
    )
    comm_match = re.search(r"## COMMERCIAL ADVOCATE AUDIT.*", text, re.DOTALL)

    sections = []
    if tech_match:
        sections.append((tech_match.group(), "tech_advocate"))
    if comm_match:
        sections.append((comm_match.group(), "commercial_advocate"))

    for section_text, agent in sections:
        claim_blocks = re.split(r"\n- Claim: ", section_text)
        for block in claim_blocks[1:]:
            lines = block.strip().split("\n")
            claim = lines[0].strip().strip('"')

            source_m = re.search(r"Source: (https?://\S+)", block)
            verdict_m = re.search(r"Verdict: (\S+)", block)
            points_m = re.search(r"Points: ([+-]?\d+)", block)
            reasoning_m = re.search(r"Reasoning: (.+?)(?=\n\n|\Z)", block, re.DOTALL)

            if not (verdict_m and points_m):
                continue

            pts = int(points_m.group(1))
            verdict = verdict_m.group(1)
            source = source_m.group(1).rstrip(").,") if source_m else ""
            reasoning = reasoning_m.group(1).strip() if reasoning_m else ""

            status_map = {
                "VERIFIED": ("valid_claim", "VERIFIED"),
                "IRRELEVANT_CONTEXT": ("irrelevant", "IRRELEVANT_CONTEXT"),
                "REJECTED": ("hallucination", "REJECTED"),
                "UNVERIFIED": ("valid_claim", "UNVERIFIED"),
            }
            etype, status = status_map.get(verdict, ("valid_claim", verdict))

            if pts != 0:
                events.append(
                    {
                        "turn": turn,
                        "agent": agent,
                        "event_type": etype,
                        "points": pts,
                        "claim": claim,
                        "source_url": source,
                        "source_status": status,
                        "reasoning": reasoning,
                    }
                )

    return events


# ── Load current JSON ──────────────────────────────────────────────────────

with open(AUDIT_PATH) as f:
    data = json.load(f)

old_events = data["scoring_events"]  # 58 mislabeled R3-only events

# ── Build correct event list ───────────────────────────────────────────────

r1_events = parse_ruling_events(
    OUTPUT_DIR / "rulings" / "round_1_inquisitor_ruling.md", 1
)
r2_events = parse_ruling_events(
    OUTPUT_DIR / "rulings" / "round_2_inquisitor_ruling.md", 2
)

# R3: events 0-9 are tech (correct), 10-28 are commercial mislabeled, 29-57 are duplicates
r3_events = []
for e in old_events[0:10]:
    r3_events.append(dict(e))
for e in old_events[10:29]:
    fixed = dict(e)
    fixed["agent"] = "commercial_advocate"
    r3_events.append(fixed)

all_events = r1_events + r2_events + r3_events

# ── Verify totals ──────────────────────────────────────────────────────────

expected = {
    1: {"tech_advocate": 40, "commercial_advocate": 75},
    2: {"tech_advocate": 60, "commercial_advocate": 120},
    3: {"tech_advocate": 25, "commercial_advocate": 180},
}

print("Verifying event totals:")
ok = True
for turn in [1, 2, 3]:
    tevts = [e for e in all_events if e["turn"] == turn]
    for agent in ["tech_advocate", "commercial_advocate"]:
        got = sum(e["points"] for e in tevts if e["agent"] == agent)
        exp = expected[turn][agent]
        status = "✓" if got == exp else "✗ MISMATCH"
        print(f"  R{turn} {agent}: {got:+d} (expect {exp:+d}) {status}")
        if got != exp:
            ok = False

if not ok:
    print("\nAbort: totals don't match. Fix parser before writing.")
    raise SystemExit(1)

print()

# ── Recompute derived fields ───────────────────────────────────────────────

# score_progression: inquisitor-only cumulative per turn
running = {"tech_advocate": 0, "commercial_advocate": 0}
score_progression = []
for turn in [1, 2, 3]:
    for e in [ev for ev in all_events if ev["turn"] == turn]:
        running[e["agent"]] += e["points"]
    score_progression.append({"after_turn": turn, "scores": dict(running)})

print("Score progression (inquisitor only):")
for sp in score_progression:
    print(f"  After R{sp['after_turn']}: {sp['scores']}")

# Humanity totals (unchanged — no bug there)
humanity = data["humanity_events"]
humanity_totals = {"tech_advocate": 0, "commercial_advocate": 0}
for h in humanity:
    humanity_totals[h["agent"]] += h["normalized_contribution"]

print(f"\nHumanity totals: {humanity_totals}")

# Final scores
final_scores = {
    agent: running[agent] + humanity_totals[agent]
    for agent in ["tech_advocate", "commercial_advocate"]
}
print(f"\nFinal scores: {final_scores}")
winner = max(final_scores, key=final_scores.get)
print(f"Winner: {winner} by {abs(final_scores['tech_advocate'] - final_scores['commercial_advocate'])} pts")

# per_turn_summary: net points including humanity
# We keep existing monologue_summary / claims_dropped etc, just fix net_points_this_turn
humanity_by_turn_agent = {}
for h in humanity:
    humanity_by_turn_agent[(h["turn"], h["agent"])] = h["normalized_contribution"]

old_summary = {s["turn"]: s for s in data["per_turn_summary"]}
new_summary = []
for turn in [1, 2, 3]:
    old = old_summary.get(turn, {})
    entry = {"turn": turn}
    for agent in ["tech_advocate", "commercial_advocate"]:
        inq_pts = sum(e["points"] for e in all_events if e["turn"] == turn and e["agent"] == agent)
        hum_pts = humanity_by_turn_agent.get((turn, agent), 0)
        net = inq_pts + hum_pts
        old_agent = old.get(agent, {})
        entry[agent] = {
            "net_points_this_turn": net,
            "score_before": old_agent.get("score_before", 0),
            "monologue_summary": old_agent.get("monologue_summary", ""),
            "claims_dropped": old_agent.get("claims_dropped", 0),
            "queries_performed": old_agent.get("queries_performed", 0),
            "backfill_attempted": old_agent.get("backfill_attempted", 0),
            "backfill_succeeded": old_agent.get("backfill_succeeded", 0),
        }
    entry["inquisitor_queries"] = old.get("inquisitor_queries", 0)
    new_summary.append(entry)

print("\nper_turn_summary net_points_this_turn:")
for s in new_summary:
    t = s["tech_advocate"]["net_points_this_turn"]
    c = s["commercial_advocate"]["net_points_this_turn"]
    print(f"  R{s['turn']}: tech={t:+d}, comm={c:+d}")

# ── Write corrected JSON ───────────────────────────────────────────────────

data["scoring_events"] = all_events
data["score_progression"] = score_progression
data["final_scores"] = final_scores
data["winner"] = winner
data["per_turn_summary"] = new_summary

with open(AUDIT_PATH, "w") as f:
    json.dump(data, f, indent=2)

print(f"\nWrote corrected {AUDIT_PATH}")

# ── Rewrite transcript round headers ──────────────────────────────────────

ROUND_NAMES = {1: "Fiscal Impact & Labor Markets", 2: "Infrastructure & Utility Impact", 3: "Rebuttals & Closing"}

# Cumulative inquisitor scores per turn (for running totals in headers)
cum_inq = {"tech_advocate": 0, "commercial_advocate": 0}
for turn in [1, 2, 3]:
    turn_path = OUTPUT_DIR / f"TRANSCRIPT_R{turn}.md"
    if not turn_path.exists():
        print(f"  SKIP: {turn_path} not found")
        continue

    tech_pts = sum(e["points"] for e in all_events if e["turn"] == turn and e["agent"] == "tech_advocate")
    comm_pts = sum(e["points"] for e in all_events if e["turn"] == turn and e["agent"] == "commercial_advocate")
    cum_inq["tech_advocate"] += tech_pts
    cum_inq["commercial_advocate"] += comm_pts

    # Add humanity for running total
    t_hum = humanity_by_turn_agent.get((turn, "tech_advocate"), 0)
    c_hum = humanity_by_turn_agent.get((turn, "commercial_advocate"), 0)
    # Running total in transcript shows inquisitor only (matches score_progression)
    tech_total = cum_inq["tech_advocate"]
    comm_total = cum_inq["commercial_advocate"]

    text = turn_path.read_text()

    # Replace the score header block (first table after "Score this round:")
    old_header_pattern = re.compile(
        r"\*\*Score this round:\*\*\n\| Tech Advocate \| Commercial Advocate \|\n\|:---:\|:---:\|\n\|.*?\|\n\n\*\*Running totals after this round:\*\*\n\| Tech Advocate \| Commercial Advocate \|\n\|:---:\|:---:\|\n\|.*?\|",
        re.DOTALL
    )

    new_header = (
        f"**Score this round:**\n"
        f"| Tech Advocate | Commercial Advocate |\n"
        f"|:---:|:---:|\n"
        f"| {tech_pts:+d} pts | {comm_pts:+d} pts |\n\n"
        f"**Running totals after this round:**\n"
        f"| Tech Advocate | Commercial Advocate |\n"
        f"|:---:|:---:|\n"
        f"| {tech_total} pts | {comm_total} pts |"
    )

    new_text = old_header_pattern.sub(new_header, text)
    if new_text == text:
        print(f"  WARNING: header pattern not matched in TRANSCRIPT_R{turn}.md")
    else:
        turn_path.write_text(new_text)
        print(f"  Updated TRANSCRIPT_R{turn}.md  (inq: {tech_pts:+d}/{comm_pts:+d}, cum: {tech_total}/{comm_total})")

# ── Rewrite TRANSCRIPT_VERDICT.md ─────────────────────────────────────────

verdict_path = OUTPUT_DIR / "TRANSCRIPT_VERDICT.md"
text = verdict_path.read_text()

# Fix final scores lines
text = re.sub(
    r"\| Tech Advocate \(Data Center\) \| \d+ pts \|",
    f"| Tech Advocate (Data Center) | {final_scores['tech_advocate']} pts |",
    text,
)
text = re.sub(
    r"\| Commercial Advocate \(Buc-ee's\) \| \d+ pts \|",
    f"| Commercial Advocate (Buc-ee's) | {final_scores['commercial_advocate']} pts |",
    text,
)

# Fix margin in verdict text
margin = abs(final_scores["tech_advocate"] - final_scores["commercial_advocate"])
text = re.sub(
    r"By a margin of \*\*\d+ points\*\*",
    f"By a margin of **{margin} points**",
    text,
)
text = re.sub(
    r"\*\*\d+ points separate caution from vision",
    f"**{margin} points separate caution from vision",
    text,
)

# Fix the factual score table rows (| 1 | +X pts | +Y pts |)
inq_by_turn = {}
for turn in [1, 2, 3]:
    t = sum(e["points"] for e in all_events if e["turn"] == turn and e["agent"] == "tech_advocate")
    c = sum(e["points"] for e in all_events if e["turn"] == turn and e["agent"] == "commercial_advocate")
    inq_by_turn[turn] = (t, c)

for turn in [1, 2, 3]:
    t, c = inq_by_turn[turn]
    text = re.sub(
        rf"\| {turn} \| [+-]\d+ pts \| [+-]\d+ pts \|",
        f"| {turn} | {t:+d} pts | {c:+d} pts |",
        text,
    )

verdict_path.write_text(text)
print(f"\nUpdated {verdict_path}")
print(f"  Final: Tech {final_scores['tech_advocate']}, Commercial {final_scores['commercial_advocate']}, margin {margin}")
print("\nDone.")
