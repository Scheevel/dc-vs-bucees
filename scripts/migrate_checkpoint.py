"""
One-time migration script: builds output/CHECKPOINT.json from existing partial output files.

Reconstructs state from:
  - output/DEBATE_TRANSCRIPT.md  — transcript entries + tech/commercial hardened theses
  - output/SCORING_AUDIT.json    — started_at, telemetry, monologue summaries
  - output/INNER_MONOLOGUE.md    — full monologue log entries

Marks completed phases:
  - mayor_open                     ✅ (opening statement in transcript)
  - round_1_mayor                  ✅ (round 1 intro in transcript)
  - round_1_tech_monologue         ✅ (tech hardened thesis in transcript)
  - round_1_commercial_monologue   ✅ (commercial hardened thesis in transcript)
  - round_1_tech_audit             ✅ (inquisitor ruling + +120 pts scoring events)

NOT marked (crashed before completing):
  - round_1_commercial_audit
  - round_1_backfill
  - rounds 2 & 3
  - mayor_verdict

Run: python -m scripts.migrate_checkpoint
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
OUTPUT = ROOT / "output"
CHECKPOINT_PATH = OUTPUT / "CHECKPOINT.json"

# ── Load source files ─────────────────────────────────────────────────────────

transcript_text = (OUTPUT / "DEBATE_TRANSCRIPT.md").read_text()
audit = json.loads((OUTPUT / "SCORING_AUDIT.json").read_text())
monologue_text = (OUTPUT / "INNER_MONOLOGUE.md").read_text()

# ── Extract transcript sections ───────────────────────────────────────────────

def extract_section(text: str, header: str, next_headers: list[str]) -> str:
    """Extract content between header and the next matching header."""
    pattern = re.escape(header)
    start = re.search(pattern, text)
    if not start:
        return ""
    content_start = start.end()
    earliest_end = len(text)
    for nh in next_headers:
        m = re.search(re.escape(nh), text[content_start:])
        if m:
            earliest_end = min(earliest_end, content_start + m.start())
    return text[content_start:earliest_end].strip()


# The transcript has these major ### headers in order:
# ### MAYOR (opening), ## Round 1, ### MAYOR, ### TECH ADVOCATE,
# ### COMMERCIAL ADVOCATE, ### INQUISITOR

# Extract role sections using explicit boundary markers in the transcript.
# The transcript structure is:
#   ### ROLE\n\n---\n\nCONTENT\n\n---\n\n
# We identify each role's start position and take content up to the next ### ROLE marker.

def extract_role_section(text: str, role: str, occurrence: int = 0) -> str:
    """Extract the Nth occurrence of a ### ROLE section, up to the next ### marker."""
    pattern = rf'### {re.escape(role)}\n'
    positions = [m.start() for m in re.finditer(pattern, text)]
    if occurrence >= len(positions):
        return ""
    start = positions[occurrence] + len(f"### {role}\n")
    # Find next ### at the same level
    next_match = re.search(r'\n### ', text[start:])
    end = start + next_match.start() if next_match else len(text)
    content = text[start:end].strip()
    # Strip leading/trailing --- separators
    content = re.sub(r'^---\s*\n*', '', content)
    content = re.sub(r'\n*\s*---\s*$', '', content)
    return content.strip()

mayor_open_content = extract_role_section(transcript_text, "MAYOR", 0)
mayor_round1_content = extract_role_section(transcript_text, "MAYOR", 1)
tech_hardened = extract_role_section(transcript_text, "TECH ADVOCATE", 0)
commercial_hardened = extract_role_section(transcript_text, "COMMERCIAL ADVOCATE", 0)

# Inquisitor section contains sub-headers (### CLAIMS AUDITED) so we need
# to capture everything from ### INQUISITOR to ## Final Scores
inq_match = re.search(r'### INQUISITOR\n(.*?)(?=\n## Final Scores|\Z)', transcript_text, re.DOTALL)
if not inq_match:
    print("ERROR: No INQUISITOR block found")
    sys.exit(1)
tech_ruling = inq_match.group(1).strip()

if not mayor_open_content:
    print("ERROR: Mayor opening not found"); sys.exit(1)
if not mayor_round1_content:
    print("ERROR: Mayor round 1 not found"); sys.exit(1)
if not tech_hardened:
    print("ERROR: Tech hardened not found"); sys.exit(1)
if not commercial_hardened:
    print("ERROR: Commercial hardened not found"); sys.exit(1)

print(f"  mayor_open:          {len(mayor_open_content)} chars")
print(f"  mayor_round_1:       {len(mayor_round1_content)} chars")
print(f"  tech_hardened:       {len(tech_hardened)} chars")
print(f"  commercial_hardened: {len(commercial_hardened)} chars")
print(f"  tech_ruling:         {len(tech_ruling)} chars")

# ── Parse inquisitor scoring events from the tech ruling ─────────────────────

def parse_events(ruling_text: str, debater_key: str, round_num: int) -> list[dict]:
    """Parse both formats:
      - debate.py native: '\\n- Claim:'
      - transcript format: '\\n**N. Claim:**'
    """
    events = []
    # Try transcript format first (bold numbered claims)
    claim_blocks = re.split(r'\n\*\*\d+\.\s+Claim:\*\*', ruling_text)
    if len(claim_blocks) < 2:
        # Fall back to native format
        claim_blocks = re.split(r'\n-\s+Claim:', ruling_text)
        prefix = "Claim:"
    else:
        prefix = ""

    for block in claim_blocks[1:]:
        block = prefix + block
        claim_match = re.search(r'"([^"]*)"', block)
        source_match = re.search(r'\*\*Source:\*\*\s*(\S+)|\bSource:\s*(\S+)', block)
        verdict_match = re.search(r'\*\*Verdict:\*\*\s*(VERIFIED|REJECTED|UNVERIFIED|IRRELEVANT_CONTEXT)|Verdict:\s*(VERIFIED|REJECTED|UNVERIFIED|IRRELEVANT_CONTEXT)', block)
        points_match = re.search(r'\*\*Points:\*\*\s*([+-]?\d+)|Points:\s*([+-]?\d+)', block)
        reasoning_match = re.search(r'\*\*Reasoning:\*\*\s*(.+?)(?:\n|$)|Reasoning:\s*(.+?)(?:\n|$)', block)
        if not (verdict_match and points_match):
            continue
        verdict = verdict_match.group(1) or verdict_match.group(2)
        points = int(points_match.group(1) or points_match.group(2))
        if verdict == "UNVERIFIED" or points == 0:
            continue
        source_raw = (source_match.group(1) or source_match.group(2)) if source_match else "none"
        url = source_raw if source_raw.startswith("http") else ""
        reasoning_raw = reasoning_match.group(1) or reasoning_match.group(2) if reasoning_match else ""
        event_type = {
            "VERIFIED": "valid_claim",
            "REJECTED": "hallucination",
            "IRRELEVANT_CONTEXT": "irrelevant",
        }.get(verdict, "valid_claim")
        events.append({
            "turn": round_num,
            "agent": debater_key,
            "event_type": event_type,
            "points": points,
            "reasoning": reasoning_raw.strip() if reasoning_raw else f"Inquisitor verdict: {verdict}",
            "claim": (claim_match.group(1)[:200] if claim_match else ""),
            "source_url": url,
            "source_status": verdict,
        })
    return events

tech_events = parse_events(tech_ruling, "tech_advocate", 1)
tech_score = sum(e["points"] for e in tech_events)
print(f"  tech_events parsed:  {len(tech_events)} events, total {tech_score} pts")

# ── Extract citations from tech ruling ───────────────────────────────────────

citations = {}
cit_claim_blocks = re.split(r'\n\*\*\d+\.\s+Claim:\*\*', tech_ruling)
if len(cit_claim_blocks) < 2:
    cit_claim_blocks = re.split(r'\n-\s+Claim:', tech_ruling)
for block in cit_claim_blocks[1:]:
    source_match = re.search(r'\*\*Source:\*\*\s*(\S+)|\bSource:\s*(\S+)', block)
    verdict_match = re.search(r'\*\*Verdict:\*\*\s*(VERIFIED|REJECTED|UNVERIFIED|IRRELEVANT_CONTEXT)|Verdict:\s*(VERIFIED|REJECTED|UNVERIFIED|IRRELEVANT_CONTEXT)', block)
    reasoning_match = re.search(r'\*\*Reasoning:\*\*\s*(.+?)(?:\n|$)|Reasoning:\s*(.+?)(?:\n|$)', block)
    if not source_match or not verdict_match:
        continue
    source = source_match.group(1) or source_match.group(2)
    if not source or not source.startswith("http"):
        continue
    verdict = verdict_match.group(1) or verdict_match.group(2)
    reasoning_raw = (reasoning_match.group(1) or reasoning_match.group(2)) if reasoning_match else ""
    reason = reasoning_raw.strip() if (reasoning_raw and verdict == "REJECTED") else ""
    citations[source] = {
        "url": source,
        "claimed_by": "tech_advocate",
        "status": verdict,
        "rejection_reason": reason,
    }

print(f"  citations extracted: {len(citations)}")

# ── Build monologue log from INNER_MONOLOGUE.md ───────────────────────────────

def extract_monologue_section(text: str, section_header: str) -> str:
    pattern = rf'### {re.escape(section_header)}\s*\n(.*?)(?=\n### |\n## |\Z)'
    m = re.search(pattern, text, re.DOTALL)
    return m.group(1).strip() if m else ""

# Find Turn 1 blocks for each agent
turn1_tech_match = re.search(r'## Turn 1 — Tech Advocate.*?(?=## Turn 1 — Commercial|## Turn 2|\Z)',
                              monologue_text, re.DOTALL)
turn1_comm_match = re.search(r'## Turn 1 — Commercial Advocate.*?(?=## Turn 2|\Z)',
                              monologue_text, re.DOTALL)

monologue_log = []

def build_monologue_entry(block_text: str, agent: str, turn: int) -> dict:
    def get_section(header):
        m = re.search(rf'### {re.escape(header)}\s*\n(.*?)(?=\n### |\n## Decision Summary|\Z)',
                      block_text, re.DOTALL)
        return m.group(1).strip() if m else ""
    claims_dropped_match = re.search(r'Claims dropped in self-review:\s*(\d+)', block_text)
    return {
        "turn": turn,
        "agent": agent,
        "score_before_turn": 0,
        "strategic_assessment": get_section("Strategic Assessment"),
        "draft_thesis": get_section("Draft Thesis"),
        "critic_feedback": get_section("Critic Feedback"),
        "hardened_thesis": get_section("Hardened Thesis (Submitted to Public Floor)"),
        "claims_dropped": int(claims_dropped_match.group(1)) if claims_dropped_match else 0,
    }

if turn1_tech_match:
    monologue_log.append(build_monologue_entry(turn1_tech_match.group(0), "tech_advocate", 1))
    print(f"  tech monologue:      extracted")
else:
    print("  WARNING: tech monologue Turn 1 not found")

if turn1_comm_match:
    monologue_log.append(build_monologue_entry(turn1_comm_match.group(0), "commercial_advocate", 1))
    print(f"  commercial monologue: extracted")
else:
    print("  WARNING: commercial monologue Turn 1 not found")

# ── Build transcript list ─────────────────────────────────────────────────────

transcript = [
    {"turn": 0, "agent": "mayor",    "role": "MAYOR",              "content": mayor_open_content},
    {"turn": 1, "agent": "mayor",    "role": "MAYOR",              "content": mayor_round1_content},
    {"turn": 1, "agent": "tech_advocate",      "role": "TECH ADVOCATE",      "content": tech_hardened},
    {"turn": 1, "agent": "commercial_advocate","role": "COMMERCIAL ADVOCATE", "content": commercial_hardened},
    {"turn": 1, "agent": "inquisitor","role": "INQUISITOR",         "content": tech_ruling},
]

# ── Build search telemetry (from audit — queries_performed was 0 at crash) ────

search_telemetry = audit.get("search_telemetry", {
    "tech_advocate": [], "commercial_advocate": [], "inquisitor": []
})

# ── Assemble phase_outputs ────────────────────────────────────────────────────

phase_outputs = {
    "mayor_open":                  {"mayor_intro": mayor_open_content},
    "round_1_mayor":               {"mayor_round_intro": mayor_round1_content},
    "round_1_tech_monologue":      {"tech_hardened": tech_hardened},
    "round_1_commercial_monologue":{"commercial_hardened": commercial_hardened},
    "round_1_tech_audit":          {"tech_ruling": tech_ruling, "tech_events": tech_events},
}

completed_phases = list(phase_outputs.keys())

# ── Assemble full checkpoint ──────────────────────────────────────────────────

checkpoint = {
    "turn": 1,
    "scores": {
        "tech_advocate": tech_score,
        "commercial_advocate": 0,
    },
    "transcript": transcript,
    "scoring_events": tech_events,
    "citations": citations,
    "started_at": audit["debate_started"],
    "monologue_log": monologue_log,
    "search_telemetry": search_telemetry,
    "backfill_log": [],
    "completed_phases": completed_phases,
    "phase_outputs": phase_outputs,
}

OUTPUT.mkdir(exist_ok=True)
CHECKPOINT_PATH.write_text(json.dumps(checkpoint, indent=2))

print(f"\n✓ CHECKPOINT.json written → {CHECKPOINT_PATH}")
print(f"  Completed phases: {completed_phases}")
print(f"  Scores: tech_advocate={tech_score}, commercial_advocate=0")
print(f"  Transcript entries: {len(transcript)}")
print(f"  Scoring events: {len(tech_events)}")
print(f"  Citations: {len(citations)}")
print(f"\nResume with: python -m src.main")