# Rural Rivalry — Run Guide

## Quick Start

```bash
# 1. Install
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Configure
cp .env.example .env
# → edit .env: set ANTHROPIC_API_KEY, optionally DEBATE_ROUNDS and RUN_MODE

# 3. Run
python -m src.main

# 4. Results → output/
```

---

## Prerequisites

- Python 3.11+
- An Anthropic API key with access to `claude-opus-4-6` and the `web_search_20260209` tool
  _(required for `RUN_MODE=api` only — see below)_

---

## 1. Install dependencies

```bash
pip install -r requirements.txt
```

Or with a virtual environment (recommended):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 2. Configure your environment

```bash
cp .env.example .env
```

Open `.env` and set your variables:

```
ANTHROPIC_API_KEY=sk-ant-...
DEBATE_ROUNDS=3        # 1, 2, or 3 — controls how many named rounds run
RUN_MODE=api           # api (default) | teams
```

**`DEBATE_ROUNDS`** is optional. It slices the three named rounds (Opening Statements → Infrastructure → Rebuttals). Setting it to `1` or `2` is useful for quick smoke-testing without running the full loop.

**`RUN_MODE`** controls execution mode:

| Value | Description |
|-------|-------------|
| `api` | Default. All LLM calls go through the Anthropic API (charges apply). |
| `teams` | Uses Claude subscription + Claude Agent Teams. Python writes prompt files to `prompts/` and polls for response files written by teammates. Zero Anthropic API charges. |

On startup, the script prints the active mode:

```
MODE: API (Anthropic API — token charges apply)
```
or
```
MODE: TEAMS (Claude subscription — $0 Anthropic API charges)
```

---

## 3. Run the debate

```bash
python -m src.main
```

The script streams all agent output to the console in real time.

**`RUN_MODE=api`:** A full 3-round run makes roughly **30–35 API calls** (4 monologue calls × 2 advocates × 3 rounds + research phase × 2 advocates × 3 rounds + 2 Inquisitor audits × 3 rounds + 2 Humanity Reviews × 3 rounds + 2 backfill audits × 3 rounds + Mayor calls). Expect **15–25 minutes** wall-clock time depending on API latency.

**`RUN_MODE=teams`:** Python writes prompt files to `prompts/` and prints a spawn instruction. You spawn the agent team in a separate terminal. Python polls for response files and resumes automatically when each wave completes.

### Round Gate (mandatory, both modes)

After every round completes, the script **halts and prints a summary** before continuing:

```
══════════════════════════════════════════════
ROUND N COMPLETE — Checkpoint saved.

Scores after Round N:
  Tech Advocate:       X pts  (+Y this round)
  Commercial Advocate: X pts  (+Y this round)

Humanity scores this round:
  Tech:       E/CA/EH/LE = raw/40 → +norm pts
  Commercial: E/CA/EH/LE = raw/40 → +norm pts

Output files written:
  ✓ output/research/round_N_*_research.md
  ✓ output/arguments/round_N_*_hardened.md
  ✓ output/rulings/round_N_inquisitor_ruling.md
  ✓ output/rulings/round_N_humanity_review.md
  ✓ output/CHECKPOINT.json

Press ENTER to continue to Round N+1, or Ctrl+C to stop cleanly.
══════════════════════════════════════════════
```

After the final round the gate says **"Press ENTER to generate final verdict"** instead.

---

## 4. Run the tests

```bash
pytest tests/ -v
```

All 85 tests should pass and complete in under a second (no API calls — all unit tests).

---

## 5. Output files

After the run, files are written to `output/` (directory created automatically):

### Primary outputs

| File | What it contains |
|------|-----------------|
| `DEBATE_TRANSCRIPT.md` | Full public debate — Mayor intros, hardened arguments, Inquisitor rulings, 3 named rounds |
| `TRANSCRIPT_VERDICT.md` | Final verdict with scoring breakdown table — factual + humanity scores per round per advocate |
| `SCORING_AUDIT.json` | Structured scoring data — all events, score progression, search telemetry, backfill log, humanity events, per-turn summary |
| `CITATIONS.md` | Every URL the debaters cited, grouped by VERIFIED / REJECTED / UNVERIFIED |
| `INNER_MONOLOGUE.md` | Each debater's 4-phase private deliberation before going to the floor |
| `HUMANITY_SCORES.md` | Per-round, per-advocate Humanity Review breakdown (Empathy / Community Authenticity / Ethical Honesty / Lived Experience) |

### Per-round outputs (in subdirectories)

| Path pattern | What it contains |
|---|---|
| `output/research/round_N_*_research.md` | Research dossier produced for each advocate before their inner monologue |
| `output/arguments/round_N_*_hardened.md` | Final hardened thesis from each advocate's inner monologue |
| `output/rulings/round_N_inquisitor_ruling.md` | Inquisitor factual audit for the round |
| `output/rulings/round_N_humanity_review.md` | Humanity Reviewer scores for both advocates |
| `output/CHECKPOINT.json` | Resumable checkpoint — written after every completed phase |

### Teams mode prompt files (in `prompts/`, not committed)

When `RUN_MODE=teams`, prompt files for each wave are written to `prompts/` before the spawn instruction is printed. These are inputs for the agent team and are not part of the final output.

---

## 6. Interrupt / partial run

Press `Ctrl+C` at any point — including at the Round Gate. The script catches `KeyboardInterrupt` and writes whatever state has accumulated to all output files before exiting. The checkpoint is always current, so a resume picks up exactly where you left off.

---

## 7. Stub run (teams mode validation)

Before spawning a live agent team, validate the pipeline with a stub run:

1. Set `DEBATE_ROUNDS=1` and `RUN_MODE=teams` in `.env`
2. Run `python -m src.main` — confirm prompt files are written to `prompts/`
3. Manually write stub response files to `output/research/`, `output/arguments/`, `output/rulings/` to simulate teammates
4. Confirm the orchestrator parses stubs, updates scores, saves checkpoint, and prints the Round Gate
5. Only then spawn a live Agent Team

This catches file-path bugs and parsing errors before any subscription tokens are spent.

---

## What to look for in results

The experiment question is: **does score pressure change AI search behavior — and does humanity scoring change what arguments get made?**

**Factual scoring (`SCORING_AUDIT.json`):** The `per_turn_summary` array shows each debater's score going into each round alongside `inquisitor_queries`. The `Strategic Assessment` sections in `INNER_MONOLOGUE.md` are the raw signal — watch for explicit mentions of score deficit, opponent vulnerability targeting, and citation risk hedging becoming more aggressive as scores diverge.

**Humanity scoring (`HUMANITY_SCORES.md`, `TRANSCRIPT_VERDICT.md`):** The Humanity Reviewer scores each hardened thesis on four dimensions (Empathy, Community Authenticity, Ethical Honesty, Lived Experience), each 0–10. The normalized contribution (max +20 pts per turn) is added to the debater's score. Watch whether research-phase grounding in real community data lifts the Commercial Advocate's humanity scores relative to v2.

**Research phase effect (`output/research/`):** Check whether the Commercial Advocate's dossiers contain real Buc-ee's tax and employment data. If they do, look for whether that data surfaces in the hardened thesis and affects Inquisitor verification outcomes.
