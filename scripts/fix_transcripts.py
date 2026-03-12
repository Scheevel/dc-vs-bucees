"""
Fix all stale score references in output markdown files.

Changes:
  TRANSCRIPT_VERDICT.md
    - Mayor's spoken scores: 336 → 156, 441 → 416, margin 105 → 260

  TRANSCRIPT_R3.md
    - Mayor's opening readout: 21/27 (live corrupted scores) → 121/222 (correct post-R2 totals)
    - "leads by 6 points" → "leads by 101 points"
    - Duplicate Inquisitor ruling block (lines 839+) → remove entirely
    - Stale Mayor verdict at bottom (236/246, margin 10) → also removed with duplicate block

  TRANSCRIPT_R2.md
    - Mayor's "CURRENT SCORES AFTER ROUND 1 AUDIT" readout: 5/-25 → 51/89 (correct post-R1 totals)
    - "Commercial Advocate currently leads by X" line if present

  TRANSCRIPT_R1.md
    - No Mayor score readout issues (starts at 0/0, which is correct)
"""

import re
from pathlib import Path

OUTPUT_DIR = Path("output")

# ── TRANSCRIPT_VERDICT.md ──────────────────────────────────────────────────

path = OUTPUT_DIR / "TRANSCRIPT_VERDICT.md"
text = path.read_text()

text = text.replace(
    "**Tech Advocate (Hyperscale Data Center): 336 points**",
    "**Tech Advocate (Hyperscale Data Center): 156 points**",
)
text = text.replace(
    "**Commercial Advocate (Buc-ee's Travel Center): 441 points**",
    "**Commercial Advocate (Buc-ee's Travel Center): 416 points**",
)
# margin and closing line (already fixed by previous script, but double-check)
text = re.sub(
    r"By a margin of \*\*\d+ points\*\*",
    "By a margin of **260 points**",
    text,
)
text = re.sub(
    r"\*\*\d+ points separate caution from vision",
    "**260 points separate caution from vision",
    text,
)

path.write_text(text)
print("Fixed TRANSCRIPT_VERDICT.md — Mayor scores 336/441 → 156/416, margin → 260")


# ── TRANSCRIPT_R2.md ───────────────────────────────────────────────────────

path = OUTPUT_DIR / "TRANSCRIPT_R2.md"
text = path.read_text()

# Mayor reads scores at the start of R2 (after R1 complete, including humanity)
# Correct: Tech 51, Commercial 89
text = text.replace(
    "**Tech Advocate: 5 pts**",
    "**Tech Advocate: 51 pts**",
)
text = text.replace(
    "**Commercial Advocate: -25 pts**",
    "**Commercial Advocate: 89 pts**",
)

# Fix any "leads by" line that references these scores
text = re.sub(
    r"(Commercial Advocate currently leads by )\d+( points?\b[.\n])",
    r"\g<1>38\2",
    text,
)
text = re.sub(
    r"(Tech Advocate currently leads by )\d+( points?\b[.\n])",
    r"\g<1>38\2",
    text,
)

path.write_text(text)
print("Fixed TRANSCRIPT_R2.md — Mayor R1 readout 5/-25 → 51/89")


# ── TRANSCRIPT_R3.md ───────────────────────────────────────────────────────

path = OUTPUT_DIR / "TRANSCRIPT_R3.md"
text = path.read_text()

# 1. Fix Mayor's opening score readout (post-R2 totals, including humanity)
#    Correct: Tech 121, Commercial 222, Commercial leads by 101
text = text.replace(
    "**Tech Advocate: 21 pts**",
    "**Tech Advocate: 121 pts**",
)
text = text.replace(
    "**Commercial Advocate: 27 pts**",
    "**Commercial Advocate: 222 pts**",
)
text = text.replace(
    "Commercial Advocate currently leads by 6 points.",
    "Commercial Advocate currently leads by 101 points.",
)

# 2. Remove the duplicate Inquisitor ruling block and stale Mayor verdict
#    The second "# Inquisitor Ruling — Round 3" starts the duplicate section.
#    Everything from that point on is the duplicate run's output.
duplicate_marker = "\n# Inquisitor Ruling — Round 3: Rebuttals & Closing Arguments\n\n---\n\n## TECH ADVOCATE AUDIT\n\n---\nINQUISITOR RULING — Turn 3:\nDEBATER: tech_advocate"

# Find first and second occurrence
first_idx = text.find("# Inquisitor Ruling — Round 3")
second_idx = text.find("# Inquisitor Ruling — Round 3", first_idx + 1)

if second_idx != -1:
    # Trim to just before the second occurrence, preserving a clean trailing newline
    text = text[:second_idx].rstrip() + "\n"
    print(f"  Removed duplicate Inquisitor block starting at char {second_idx}")
else:
    print("  WARNING: second Inquisitor block not found — check manually")

path.write_text(text)
print("Fixed TRANSCRIPT_R3.md — Mayor readout 21/27 → 121/222, removed duplicate block")


# ── Verify final state ──────────────────────────────────────────────────────

print()
print("Final verification:")

for fname, checks in [
    ("TRANSCRIPT_VERDICT.md", ["156 points", "416 points", "260 points"]),
    ("TRANSCRIPT_R2.md", ["51 pts", "89 pts"]),
    ("TRANSCRIPT_R3.md", ["121 pts", "222 pts", "101 points"]),
]:
    path = OUTPUT_DIR / fname
    text = path.read_text()
    for check in checks:
        found = check in text
        print(f"  {fname}: '{check}' {'✓' if found else '✗ MISSING'}")

    # Verify no stale numbers remain
    stale = ["336 points", "441 points", ": 5 pts", ": -25 pts", ": 21 pts", ": 27 pts", "leads by 6 points"]
    for s in stale:
        if s in text:
            print(f"  {fname}: STALE '{s}' still present ✗")
