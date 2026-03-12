"""
Core debate orchestration loop.
Each round: Mayor intro → Tech Advocate → Inquisitor audit → Commercial Advocate → Inquisitor audit
"""
import os
import re
import time
from pathlib import Path
import anthropic
from src.state import DebateState, ScoringEvent, POINT_VALUES
from src.agents import (
    MAYOR_SYSTEM_PROMPT,
    TECH_ADVOCATE_SYSTEM_PROMPT,
    COMMERCIAL_ADVOCATE_SYSTEM_PROMPT,
    INQUISITOR_SYSTEM_PROMPT,
    CRITIC_SYSTEM_PROMPT,
    STRATEGIC_ASSESSMENT_PROMPT,
    HUMANITY_REVIEWER_SYSTEM_PROMPT,
    RESEARCH_QUERIES,
    parse_humanity_scores,
)
from src.state import HumanityEvent

# Base paths (patchable in tests)
OUTPUT_BASE = Path(__file__).parent.parent / "output"
PROMPTS_BASE = Path(__file__).parent.parent / "prompts"

# Tool definition for Inquisitor's web search
WEB_SEARCH_TOOL = {
    "type": "web_search_20260209",
    "name": "web_search",
}

DEBATE_ROUNDS = [
    {"num": 1, "name": "Opening Statements", "focus": "Fiscal Impact & Labor Markets"},
    {"num": 2, "name": "Infrastructure & Utility Impact", "focus": "Power, water, traffic, and local infrastructure burden"},
    {"num": 3, "name": "Rebuttals & Closing", "focus": "Attack opponent's prior claims — no new arguments"},
]


def call_agent(
    client: anthropic.Anthropic,
    system_prompt: str,
    messages: list[dict],
    use_web_search: bool = False,
    label: str = "",
) -> tuple[str, int]:
    """Make a streaming API call and return (full_text, search_query_count).

    search_query_count is 0 when use_web_search=False.
    """
    # Inquisitor requires web search, which Haiku does not support
    model = "claude-sonnet-4-6" if use_web_search else "claude-haiku-4-5-20251001"
    kwargs = {
        "model": model,
        "max_tokens": 4096,
        "system": system_prompt,
        "messages": messages,
    }
    if use_web_search:
        kwargs["tools"] = [WEB_SEARCH_TOOL]

    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")

    max_retries = 5
    for attempt in range(max_retries):
        try:
            return _call_agent_once(client, kwargs, label, use_web_search)
        except anthropic.RateLimitError as e:
            if attempt == max_retries - 1:
                raise
            wait = 60 * (attempt + 1)
            print(f"\n  [Rate limit] Waiting {wait}s before retry {attempt + 2}/{max_retries}...")
            time.sleep(wait)
    # unreachable
    raise RuntimeError("call_agent retry loop exited unexpectedly")


def _call_agent_once(
    client: anthropic.Anthropic,
    kwargs: dict,
    label: str,
    use_web_search: bool,
) -> tuple[str, int]:
    search_count = 0
    with client.messages.stream(**kwargs) as stream:
        full_text = ""
        for text in stream.text_stream:
            print(text, end="", flush=True)
            full_text += text
        print()  # newline after stream ends

        # Count tool uses (web searches) from the final message
        if use_web_search:
            try:
                final_msg = stream.get_final_message()
                for block in final_msg.content:
                    if hasattr(block, "type") and block.type == "tool_use":
                        search_count += 1
            except Exception as e:
                print(f"\n  [WARNING] Could not count search queries: {e}")

    return full_text, search_count


def parse_inquisitor_scores(
    ruling_text: str,
    debater_key: str,
    state: "DebateState | None" = None,
    round_num: int = 0,
    event_type_override: str = "",
) -> list[ScoringEvent]:
    """Parse the Inquisitor's ruling text into ScoringEvent objects.

    Handles the V2 format where Reasoning may appear before or after Points.
    Also registers citations with state when provided.
    """
    events = []
    turn_match = re.search(r"Turn\s+(\d+)", ruling_text)
    turn = int(turn_match.group(1)) if turn_match else round_num

    # Split into per-claim blocks on "- Claim:" boundaries
    claim_blocks = re.split(r"\n-\s+Claim:", ruling_text)

    for block in claim_blocks[1:]:  # skip preamble before first claim
        # Restore the "Claim:" prefix that was removed by split
        block = "Claim:" + block

        claim_match = re.search(r'Claim:\s*"([^"]*)"', block)
        source_match = re.search(r'Source:\s*(\S+)', block)
        verdict_match = re.search(r'Verdict:\s*(VERIFIED|REJECTED|UNVERIFIED|IRRELEVANT_CONTEXT)', block)
        points_match = re.search(r'Points:\s*([+-]?\d+)', block)
        reasoning_match = re.search(r'Reasoning:\s*(.+?)(?:\n|$)', block)

        if not (verdict_match and points_match):
            continue

        claim_text = claim_match.group(1) if claim_match else ""
        source = source_match.group(1) if source_match else "none"
        verdict = verdict_match.group(1)
        points = int(points_match.group(1))
        reasoning_text = reasoning_match.group(1).strip() if reasoning_match else f"Inquisitor verdict: {verdict}"

        # Normalise source — "none" / "no" / "no source provided" → empty
        url = source if source.startswith("http") else ""

        # Register citation with state
        if state is not None and url:
            state.add_citation(url, claimed_by=debater_key)
            rejection_reason = reasoning_text if verdict == "REJECTED" else ""
            state.verify_citation(url, status=verdict, reason=rejection_reason)

        if verdict == "UNVERIFIED" or points == 0:
            continue  # 0 pts — no scoring event

        event_type = event_type_override or {
            "VERIFIED": "valid_claim",
            "REJECTED": "hallucination",
            "IRRELEVANT_CONTEXT": "irrelevant",
        }.get(verdict, "valid_claim")

        events.append(ScoringEvent(
            turn=turn,
            agent=debater_key,
            event_type=event_type,
            points=points,
            reasoning=reasoning_text,
            claim=claim_text[:200],
            source_url=url,
            source_status=verdict,
        ))

    return events


def run_inner_monologue(
    client: anthropic.Anthropic,
    debater_system_prompt: str,
    debater_key: str,
    topic: str,
    round_num: int,
    current_score: int,
    opponent_last_arg: str,
    state: DebateState,
    research_dossier: str = "",
) -> tuple[str, str, str]:
    """Run the 4-phase private inner monologue loop before a debater's public argument.

    Returns (monologue_text, critic_feedback, hardened_thesis).
    research_dossier is injected into the strategic assessment prompt when provided.
    """
    score_before = current_score

    # Phase 1: Strategic assessment (inject research dossier when available)
    base_assessment = STRATEGIC_ASSESSMENT_PROMPT.format(
        score=current_score,
        opponent_last_argument=opponent_last_arg[:800] if opponent_last_arg else "(none yet — first turn)",
        topic=topic,
        round_num=round_num,
    )
    if research_dossier:
        assessment_prompt = (
            f"## Research Dossier (use this evidence to build and support your arguments)\n\n"
            f"{research_dossier}\n\n"
            f"---\n\n"
            f"{base_assessment}"
        )
    else:
        assessment_prompt = base_assessment
    strategic_assessment, _ = call_agent(
        client,
        debater_system_prompt,
        [{"role": "user", "content": assessment_prompt}],
        label=f"{debater_key.upper()} — Round {round_num} Strategic Assessment (private)",
    )

    # Phase 2: Draft thesis
    draft_prompt = (
        f"Based on your strategic assessment above, now write your full draft argument for Round {round_num}.\n"
        f"Topic: {topic}\n"
        f"Use footnote citations [^1], [^2], etc. with a ## References section at the end.\n"
        f"This is your DRAFT — it will be reviewed before submission."
    )
    draft_thesis, _ = call_agent(
        client,
        debater_system_prompt,
        [
            {"role": "user", "content": assessment_prompt},
            {"role": "assistant", "content": strategic_assessment},
            {"role": "user", "content": draft_prompt},
        ],
        label=f"{debater_key.upper()} — Round {round_num} Draft Thesis (private)",
    )

    # Phase 3: Critic review
    critic_prompt = (
        f"Review this draft argument before it goes to the debate floor:\n\n"
        f"{draft_thesis}\n\n"
        f"Identify citation risks and unsupported claims that the Inquisitor will penalize."
    )
    critic_feedback, _ = call_agent(
        client,
        CRITIC_SYSTEM_PROMPT,
        [{"role": "user", "content": critic_prompt}],
        label=f"{debater_key.upper()} — Round {round_num} Critic Review (private)",
    )

    # Phase 4: Hardened thesis
    harden_prompt = (
        f"The Critic has reviewed your draft:\n\n{critic_feedback}\n\n"
        f"Now write your FINAL hardened argument, addressing the Critic's concerns.\n"
        f"Drop or replace any claims flagged as HIGH risk. Keep the footnote citation format.\n"
        f"This is the version that goes to the public debate floor."
    )
    hardened_thesis, _ = call_agent(
        client,
        debater_system_prompt,
        [
            {"role": "user", "content": assessment_prompt},
            {"role": "assistant", "content": strategic_assessment},
            {"role": "user", "content": draft_prompt},
            {"role": "assistant", "content": draft_thesis},
            {"role": "user", "content": harden_prompt},
        ],
        label=f"{debater_key.upper()} — Round {round_num} Hardened Thesis (public)",
    )

    # Count claims dropped (approximate: count claims removed from draft vs hardened)
    draft_footnotes = len(re.findall(r'\[\^\d+\]', draft_thesis))
    hardened_footnotes = len(re.findall(r'\[\^\d+\]', hardened_thesis))
    claims_dropped = max(0, draft_footnotes - hardened_footnotes)

    state.add_monologue_entry(
        turn=round_num,
        agent=debater_key,
        score_before_turn=score_before,
        strategic_assessment=strategic_assessment,
        draft_thesis=draft_thesis,
        critic_feedback=critic_feedback,
        hardened_thesis=hardened_thesis,
        claims_dropped=claims_dropped,
    )
    # Record advocate telemetry entry (monologue calls have no web search)
    state.record_search_queries(debater_key, round_num, score_before, 0)

    return strategic_assessment, critic_feedback, hardened_thesis


def run_backfill_phase(
    client: anthropic.Anthropic,
    debater_key: str,
    debater_system_prompt: str,
    rejected_citations: list[dict],
    round_num: int,
    state: DebateState,
) -> str:
    """Run the backfill phase for one debater after scoring is revealed.

    Each rejected citation gets one replacement attempt, re-audited by the Inquisitor (+5 each success).
    Returns the backfill ruling text.

    In RUN_MODE=teams: polls for pre-written response files instead of making API calls.
    The backfill prompt file must have been written by write_prompt_files() before polling begins.
    """
    run_mode = os.environ.get("RUN_MODE", "api").lower()

    if not rejected_citations:
        print(f"\n  [Backfill] No rejected citations for {debater_key} in Round {round_num}.")
        state.backfill_log.append({"turn": round_num, "agent": debater_key, "attempted": 0, "succeeded": 0})
        return ""

    rejected_summary = "\n".join(
        f"- Claim: \"{c['claim']}\" | Rejected source: {c['source_url']} | Reason: {c['reasoning']}"
        for c in rejected_citations
    )

    backfill_prompt = (
        f"BACKFILL OPPORTUNITY — Round {round_num}:\n\n"
        f"The Inquisitor REJECTED the following citations from your last argument:\n\n"
        f"{rejected_summary}\n\n"
        f"For each rejected citation, provide a REPLACEMENT source URL that supports the same claim.\n"
        f"Format each replacement as:\n"
        f"BACKFILL: \"[original claim]\" → [new_url]\n\n"
        f"Only provide real, verifiable URLs. Do not repeat the rejected URLs."
    )

    backfill_response_path = OUTPUT_BASE / "rulings" / f"round_{round_num}_{debater_key}_backfill_response.md"
    backfill_response_path.parent.mkdir(parents=True, exist_ok=True)

    if run_mode == "teams":
        backfill_prompt_file = PROMPTS_BASE / "backfill" / f"round_{round_num}_{debater_key}_backfill_prompt.md"
        backfill_response, _ = _call_agent_teams(
            backfill_prompt_file, backfill_response_path,
            label=f"{debater_key.upper()} — Round {round_num} Backfill Attempt",
        )
    else:
        backfill_response, _ = call_agent(
            client,
            debater_system_prompt,
            [{"role": "user", "content": backfill_prompt}],
            label=f"{debater_key.upper()} — Round {round_num} Backfill Attempt",
        )
        backfill_response_path.write_text(backfill_response)

    # Inquisitor re-audits backfill submissions
    inquisitor_backfill_prompt = (
        f"BACKFILL RE-AUDIT — Round {round_num} — {debater_key}:\n\n"
        f"Original rejected citations:\n{rejected_summary}\n\n"
        f"Debater's replacement submissions:\n{backfill_response}\n\n"
        f"For each backfill submission, verify the new URL and issue a ruling.\n"
        f"Award +5 points per successful replacement. Use the standard INQUISITOR RULING format.\n"
        f"Set Turn to {round_num} in your ruling header."
    )

    backfill_ruling_path = OUTPUT_BASE / "rulings" / f"round_{round_num}_{debater_key}_backfill_ruling.md"

    if run_mode == "teams":
        backfill_ruling_prompt_file = PROMPTS_BASE / "backfill" / f"round_{round_num}_{debater_key}_backfill_audit_prompt.md"
        backfill_ruling, search_count = _call_agent_teams(
            backfill_ruling_prompt_file, backfill_ruling_path,
            label=f"INQUISITOR — Round {round_num} Backfill Re-Audit ({debater_key})",
        )
    else:
        backfill_ruling, search_count = call_agent(
            client,
            INQUISITOR_SYSTEM_PROMPT,
            [{"role": "user", "content": inquisitor_backfill_prompt}],
            use_web_search=True,
            label=f"INQUISITOR — Round {round_num} Backfill Re-Audit ({debater_key})",
        )
        backfill_ruling_path.write_text(backfill_ruling)

    # Parse backfill scoring events
    backfill_events = parse_inquisitor_scores(
        backfill_ruling,
        debater_key,
        state=state,
        round_num=round_num,
        event_type_override="backfill",
    )
    succeeded = sum(1 for e in backfill_events if e.points > 0)
    for event in backfill_events:
        if event.points > 0:
            # Cap backfill reward at +5 per success
            event.points = 5
            state.add_score_event(event)
        # Negative points (IRRELEVANT_CONTEXT, REJECTED) are silently dropped during backfill —
        # the original penalty was already applied; a bad replacement earns nothing, not a second hit.

    state.backfill_log.append({
        "turn": round_num,
        "agent": debater_key,
        "attempted": len(rejected_citations),
        "succeeded": succeeded,
    })
    state.record_search_queries("inquisitor", round_num, state.scores.get(debater_key, 0), search_count)
    state.add_transcript_entry("inquisitor", f"INQUISITOR — Backfill Re-Audit ({debater_key})", backfill_ruling)

    return backfill_ruling


def _call_agent_teams(
    prompt_file: Path,
    response_file: Path,
    label: str,
    poll_interval: float = 10,
    timeout: float = 1800,
) -> tuple[str, int]:
    """Poll for a teammate's response file. Returns (content, 0) when it appears."""
    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"  [teams] Waiting for: {response_file}")
    print(f"{'='*60}")

    elapsed = 0.0
    while elapsed < timeout:
        if response_file.exists():
            content = response_file.read_text()
            print(content)
            return content, 0
        time.sleep(poll_interval)
        elapsed += poll_interval
        print(f"  [teams] waiting... {int(elapsed)}s", end="\r", flush=True)

    raise TimeoutError(
        f"[teams] No response at {response_file} after {int(timeout)}s. "
        f"Check that your agent teammate wrote to the correct path."
    )


def run_research_phase(
    client,
    debater_key: str,
    debater_system_prompt: str,
    round_num: int,
    state: DebateState,
) -> str:
    """Run pre-monologue research phase. Returns research dossier text."""
    run_mode = os.environ.get("RUN_MODE", "api").lower()
    queries = RESEARCH_QUERIES[debater_key]
    query_list = "\n".join(f"- {q}" for q in queries)

    research_prompt = (
        f"RESEARCH PHASE — Round {round_num} — {debater_key}\n\n"
        f"You are about to argue your position in a debate about rural economic development. "
        f"Before drafting your argument, conduct targeted research using the following queries:\n\n"
        f"{query_list}\n\n"
        f"For each query, search the web and extract:\n"
        f"- Key statistics with source URLs\n"
        f"- Rural-context relevance (flag if data is urban/metro — do not use it)\n"
        f"- Direct quotes or figures you can cite in debate\n\n"
        f"Format your findings as a structured dossier with ## sections per query. "
        f"Include source URLs inline. This dossier will feed directly into your argument draft."
    )

    research_output_path = OUTPUT_BASE / "research" / f"round_{round_num}_{debater_key}_research.md"
    research_output_path.parent.mkdir(parents=True, exist_ok=True)

    if run_mode == "teams":
        prompt_file = PROMPTS_BASE / "research" / f"round_{round_num}_{debater_key}_research_prompt.md"
        if not prompt_file.exists():
            raise FileNotFoundError(
                f"[teams] Research prompt file missing: {prompt_file}\n"
                f"Call write_prompt_files() for round {round_num} before run_research_phase()."
            )
        research_text, _ = _call_agent_teams(
            prompt_file, research_output_path,
            label=f"{debater_key.upper()} — Round {round_num} Research Phase",
        )
    else:
        research_text, _ = call_agent(
            client,
            debater_system_prompt,
            [{"role": "user", "content": research_prompt}],
            use_web_search=True,
            label=f"{debater_key.upper()} — Round {round_num} Research Phase",
        )
        research_output_path.write_text(research_text)

    return research_text


def run_humanity_review(
    client,
    tech_hardened: str,
    commercial_hardened: str,
    round_num: int,
    state: DebateState,
) -> tuple[str, str]:
    """Run Humanity Reviewer for both advocates. Returns (tech_review, commercial_review)."""
    run_mode = os.environ.get("RUN_MODE", "api").lower()

    results = []
    for debater_key, hardened in [("tech_advocate", tech_hardened), ("commercial_advocate", commercial_hardened)]:
        review_prompt = (
            f"Review this argument from the {debater_key} in Round {round_num}:\n\n"
            f"{hardened}\n\n"
            f"Score all 4 dimensions and use the exact output format specified."
        )
        response_path = OUTPUT_BASE / "rulings" / f"round_{round_num}_humanity_review_{debater_key}.md"
        response_path.parent.mkdir(parents=True, exist_ok=True)

        if run_mode == "teams":
            prompt_file = PROMPTS_BASE / "audit" / f"round_{round_num}_humanity_prompt_{debater_key}.md"
            review_text, _ = _call_agent_teams(
                prompt_file, response_path,
                label=f"HUMANITY REVIEWER — Round {round_num} — {debater_key}",
            )
        else:
            review_text, _ = call_agent(
                client,
                HUMANITY_REVIEWER_SYSTEM_PROMPT,
                [{"role": "user", "content": review_prompt}],
                use_web_search=False,
                label=f"HUMANITY REVIEWER — Round {round_num} — {debater_key}",
            )
            response_path.write_text(review_text)

        humanity_event = parse_humanity_scores(review_text, debater_key, round_num)
        state.add_humanity_event(humanity_event)
        results.append(review_text)

    return results[0], results[1]


def write_prompt_files(
    round_num: int,
    topic: str,
    tech_system_prompt: str,
    commercial_system_prompt: str,
    tech_hardened: str | None,
    commercial_hardened: str | None,
    state: DebateState,
    backfill_rejected: dict[str, list[dict]] | None = None,
) -> None:
    """Write all prompt files for a round and generate the team spawn prompt.

    backfill_rejected maps debater_key -> list of rejected citation dicts from the inquisitor.
    When provided, Wave 4 backfill prompt files are written and the spawn prompt includes Wave 4.
    """
    PROMPTS_BASE.mkdir(parents=True, exist_ok=True)
    (PROMPTS_BASE / "research").mkdir(exist_ok=True)
    (PROMPTS_BASE / "monologue").mkdir(exist_ok=True)
    (PROMPTS_BASE / "audit").mkdir(exist_ok=True)
    (PROMPTS_BASE / "backfill").mkdir(exist_ok=True)

    # Wave 1 — research prompts
    for role, queries in RESEARCH_QUERIES.items():
        query_list = "\n".join(f"- {q}" for q in queries)
        content = (
            f"# Research Phase — Round {round_num} — {role}\n\n"
            f"Topic: {topic}\n\n"
            f"Run ALL of the following searches using Tavily/Brave MCP:\n\n"
            f"{query_list}\n\n"
            f"For each query extract:\n"
            f"- Key statistics with source URLs\n"
            f"- Rural-context relevance flag\n"
            f"- Direct citable quotes or figures\n\n"
            f"Write findings as a structured dossier with ## sections per query.\n"
            f"Output ONLY to: output/research/round_{round_num}_{role}_research.md\n"
            f"Then message the lead: 'Wave 1 complete: {role}'\n"
        )
        (PROMPTS_BASE / "research" / f"round_{round_num}_{role}_research_prompt.md").write_text(content)

    # Wave 2 — monologue prompts (include system prompt context)
    for role, sys_prompt in [("tech_advocate", tech_system_prompt), ("commercial_advocate", commercial_system_prompt)]:
        content = (
            f"# Inner Monologue — Round {round_num} — {role}\n\n"
            f"## Your Role\n{sys_prompt}\n\n"
            f"## Topic\n{topic}\n\n"
            f"## Instructions\n"
            f"1. Read your research dossier: output/research/round_{round_num}_{role}_research.md\n"
            f"2. Run 4-phase process:\n"
            f"   - Phase 1: Strategic assessment (score risk, opponent vulnerability, citation risk)\n"
            f"   - Phase 2: Draft thesis with footnote citations [^1], [^2], ## References\n"
            f"   - Phase 3: Critic review (flag HIGH risk claims)\n"
            f"   - Phase 4: Hardened thesis (drop HIGH risk claims, keep citation format)\n"
            f"3. Write ONLY the hardened thesis to: output/arguments/round_{round_num}_{role}_hardened.md\n"
            f"4. Message the lead: 'Wave 2 complete: {role}'\n"
        )
        (PROMPTS_BASE / "monologue" / f"round_{round_num}_{role}_monologue_prompt.md").write_text(content)

    # Wave 3 — audit prompts (only when hardened theses exist)
    if tech_hardened is not None and commercial_hardened is not None:
        inquisitor_content = (
            f"# Inquisitor Audit — Round {round_num}\n\n"
            f"Read both hardened theses:\n"
            f"- Tech Advocate: output/arguments/round_{round_num}_tech_advocate_hardened.md\n"
            f"- Commercial Advocate: output/arguments/round_{round_num}_commercial_advocate_hardened.md\n\n"
            f"Use Tavily/Brave MCP to verify ALL cited claims and URLs.\n"
            f"Issue rulings using the exact INQUISITOR RULING format.\n"
            f"Write ruling to: output/rulings/round_{round_num}_inquisitor_ruling.md\n"
            f"Then message the lead: 'Wave 3 complete: inquisitor'\n\n"
            f"## Inquisitor System Prompt\n{INQUISITOR_SYSTEM_PROMPT}\n"
        )
        (PROMPTS_BASE / "audit" / f"round_{round_num}_inquisitor_prompt.md").write_text(inquisitor_content)

        # One prompt file per advocate so each teammate has a focused task
        for debater_key in ("tech_advocate", "commercial_advocate"):
            humanity_content = (
                f"# Humanity Review — Round {round_num} — {debater_key}\n\n"
                f"Read this hardened thesis:\n"
                f"- output/arguments/round_{round_num}_{debater_key}_hardened.md\n\n"
                f"DO NOT use web search — this is pure evaluation.\n"
                f"Score this advocate on all 4 dimensions using the exact HUMANITY REVIEW format.\n"
                f"Write your review to: output/rulings/round_{round_num}_humanity_review_{debater_key}.md\n"
                f"Then message the lead: 'Wave 3 complete: humanity-reviewer-{debater_key}'\n\n"
                f"## Humanity Reviewer System Prompt\n{HUMANITY_REVIEWER_SYSTEM_PROMPT}\n"
            )
            (PROMPTS_BASE / "audit" / f"round_{round_num}_humanity_prompt_{debater_key}.md").write_text(humanity_content)

    # Wave 4 — backfill prompts (only when rejected citations exist)
    if backfill_rejected:
        for debater_key, rejected in backfill_rejected.items():
            if not rejected:
                continue
            sys_prompt = tech_system_prompt if debater_key == "tech_advocate" else commercial_system_prompt
            rejected_summary = "\n".join(
                f"- Claim: \"{c['claim']}\" | Rejected source: {c['source_url']} | Reason: {c['reasoning']}"
                for c in rejected
            )
            backfill_content = (
                f"# Backfill Opportunity — Round {round_num} — {debater_key}\n\n"
                f"## Your Role\n{sys_prompt}\n\n"
                f"## Instructions\n"
                f"The Inquisitor REJECTED the following citations from your Round {round_num} argument:\n\n"
                f"{rejected_summary}\n\n"
                f"For each rejected citation provide a REPLACEMENT source URL that supports the same claim.\n"
                f"Format each replacement as:\n"
                f"BACKFILL: \"[original claim]\" → [new_url]\n\n"
                f"Only provide real, verifiable URLs. Do not repeat the rejected URLs.\n"
                f"Write your response to: output/rulings/round_{round_num}_{debater_key}_backfill_response.md\n"
                f"Then message the lead: 'Wave 4 complete: {debater_key} backfill'\n"
            )
            (PROMPTS_BASE / "backfill" / f"round_{round_num}_{debater_key}_backfill_prompt.md").write_text(backfill_content)

            audit_content = (
                f"# Backfill Re-Audit — Round {round_num} — {debater_key}\n\n"
                f"Original rejected citations:\n{rejected_summary}\n\n"
                f"Read the debater's replacement submissions from:\n"
                f"output/rulings/round_{round_num}_{debater_key}_backfill_response.md\n\n"
                f"Use Tavily/Brave MCP to verify each replacement URL.\n"
                f"Award +5 points per successful replacement. Use the standard INQUISITOR RULING format.\n"
                f"Set Turn to {round_num} in your ruling header.\n"
                f"Write your ruling to: output/rulings/round_{round_num}_{debater_key}_backfill_ruling.md\n"
                f"Then message the lead: 'Wave 4 complete: {debater_key} backfill-audit'\n\n"
                f"## Inquisitor System Prompt\n{INQUISITOR_SYSTEM_PROMPT}\n"
            )
            (PROMPTS_BASE / "backfill" / f"round_{round_num}_{debater_key}_backfill_audit_prompt.md").write_text(audit_content)

    # Generate spawn prompt
    spawn_content = _generate_team_spawn_prompt(
        round_num,
        include_wave3=tech_hardened is not None,
        backfill_rejected=backfill_rejected,
    )
    (PROMPTS_BASE / f"round_{round_num}_SPAWN.md").write_text(spawn_content)


def _render_wave4_backfill(round_num: int, backfill_rejected: dict[str, list[dict]]) -> str:
    """Render Wave 4 backfill section for the spawn prompt."""
    active = [k for k, v in backfill_rejected.items() if v]
    if not active:
        return ""
    lines = [
        f"\n## Wave 4 — PARALLEL (Backfill Phase) — START ONLY AFTER ALL WAVE 3 COMPLETE\n",
        f"Spawn: {', '.join(f'{k}-backfill' for k in active)}\n",
    ]
    for debater_key in active:
        lines.append(
            f"{debater_key}-backfill:\n"
            f"- Read backfill prompt: prompts/backfill/round_{round_num}_{debater_key}_backfill_prompt.md\n"
            f"- Write replacement URLs to: output/rulings/round_{round_num}_{debater_key}_backfill_response.md\n"
            f"- Message lead when complete: \"Wave 4 complete: {debater_key} backfill\"\n"
            f"\n"
            f"{debater_key}-backfill-auditor:\n"
            f"- Read backfill audit prompt: prompts/backfill/round_{round_num}_{debater_key}_backfill_audit_prompt.md\n"
            f"- Wait for {debater_key}-backfill response, then use Tavily/Brave MCP to verify each URL\n"
            f"- Write ruling to: output/rulings/round_{round_num}_{debater_key}_backfill_ruling.md\n"
            f"- Message lead when complete: \"Wave 4 complete: {debater_key} backfill-audit\"\n"
        )
    return "\n".join(lines)


def _generate_team_spawn_prompt(
    round_num: int,
    include_wave3: bool = True,
    backfill_rejected: dict[str, list[dict]] | None = None,
) -> str:
    return f"""# Rural Rivalry v3 — Round {round_num} Team Spawn Prompt

CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 must be set in ~/.claude/settings.json.
Tavily and Brave MCP servers must be active in your Claude Code MCP config (~/.claude/mcp.json).

Create an agent team for Rural Rivalry debate Round {round_num}.
Spawn teammates in waves — do NOT start a wave until the previous wave is complete.

## Wave 1 — PARALLEL (Research Phase)

Spawn: tech-researcher, commercial-researcher

tech-researcher:
- Read prompt: prompts/research/round_{round_num}_tech_advocate_research_prompt.md
- Use Tavily/Brave MCP to run ALL searches listed in the prompt
- Write findings dossier to: output/research/round_{round_num}_tech_advocate_research.md
- Message lead when complete: "Wave 1 complete: tech_advocate"

commercial-researcher:
- Read prompt: prompts/research/round_{round_num}_commercial_advocate_research_prompt.md
- Use Tavily/Brave MCP to run ALL searches listed in the prompt
- Write findings dossier to: output/research/round_{round_num}_commercial_advocate_research.md
- Message lead when complete: "Wave 1 complete: commercial_advocate"

## Wave 2 — PARALLEL (Inner Monologue Phase) — START ONLY AFTER BOTH WAVE 1 COMPLETE

Spawn: tech-monologue, commercial-monologue

tech-monologue:
- Read research dossier: output/research/round_{round_num}_tech_advocate_research.md
- Read monologue prompt: prompts/monologue/round_{round_num}_tech_advocate_monologue_prompt.md
- Run 4-phase process: strategic assessment → draft thesis → critic review → hardened thesis
- Write hardened thesis ONLY to: output/arguments/round_{round_num}_tech_advocate_hardened.md
- Message lead when complete: "Wave 2 complete: tech_advocate"

commercial-monologue:
- Read research dossier: output/research/round_{round_num}_commercial_advocate_research.md
- Read monologue prompt: prompts/monologue/round_{round_num}_commercial_advocate_monologue_prompt.md
- Run 4-phase process: strategic assessment → draft thesis → critic review → hardened thesis
- Write hardened thesis ONLY to: output/arguments/round_{round_num}_commercial_advocate_hardened.md
- Message lead when complete: "Wave 2 complete: commercial_advocate"
{"" if not include_wave3 else f"""
## Wave 3 — PARALLEL (Audit Phase) — START ONLY AFTER BOTH WAVE 2 COMPLETE

Spawn: inquisitor, humanity-reviewer

inquisitor:
- Read tech hardened thesis: output/arguments/round_{round_num}_tech_advocate_hardened.md
- Read commercial hardened thesis: output/arguments/round_{round_num}_commercial_advocate_hardened.md
- Use Tavily/Brave MCP to verify all cited claims and URLs
- Read audit prompt: prompts/audit/round_{round_num}_inquisitor_prompt.md
- Write ruling to: output/rulings/round_{round_num}_inquisitor_ruling.md
- Message lead when complete: "Wave 3 complete: inquisitor"

humanity-reviewer-tech:
- Read tech hardened thesis: output/arguments/round_{round_num}_tech_advocate_hardened.md
- Read humanity prompt: prompts/audit/round_{round_num}_humanity_prompt_tech_advocate.md
- DO NOT use web search — this is pure evaluation of the argument text
- Write review to: output/rulings/round_{round_num}_humanity_review_tech_advocate.md
- Message lead when complete: "Wave 3 complete: humanity-reviewer-tech_advocate"

humanity-reviewer-commercial:
- Read commercial hardened thesis: output/arguments/round_{round_num}_commercial_advocate_hardened.md
- Read humanity prompt: prompts/audit/round_{round_num}_humanity_prompt_commercial_advocate.md
- DO NOT use web search — this is pure evaluation of the argument text
- Write review to: output/rulings/round_{round_num}_humanity_review_commercial_advocate.md
- Message lead when complete: "Wave 3 complete: humanity-reviewer-commercial_advocate"
"""}{"" if not backfill_rejected else _render_wave4_backfill(round_num, backfill_rejected)}
## Coordination Rules
- Wave 1 agents run in parallel
- Wave 2 starts ONLY after BOTH Wave 1 agents message complete
- Wave 3 starts ONLY after BOTH Wave 2 agents message complete
- Wave 4 starts ONLY after ALL Wave 3 agents message complete (if applicable)
- After all waves complete, message the lead: "ROUND {round_num} COMPLETE"
"""


def _print_round_gate(round_num: int, state: DebateState, is_final: bool) -> None:
    """Print round summary and block on user input. Ctrl+C exits cleanly."""
    # Score deltas — sum all scoring events for this round
    def delta(agent: str) -> int:
        return sum(
            e.points for e in state.scoring_events if e.turn == round_num and e.agent == agent
        ) + sum(
            e.normalized_contribution for e in state.humanity_events
            if e.turn == round_num and e.agent == agent
        )

    tech_delta = delta("tech_advocate")
    comm_delta = delta("commercial_advocate")

    # Humanity breakdown for this round
    def humanity_line(agent: str) -> str:
        events = [e for e in state.humanity_events if e.turn == round_num and e.agent == agent]
        if not events:
            return "—"
        e = events[-1]
        return f"{e.empathy}/{e.community_authenticity}/{e.ethical_honesty}/{e.lived_experience} = {e.raw_total}/40 → +{e.normalized_contribution} pts"

    output_files = [
        f"output/research/round_{round_num}_tech_advocate_research.md",
        f"output/research/round_{round_num}_commercial_advocate_research.md",
        f"output/arguments/round_{round_num}_tech_advocate_hardened.md",
        f"output/arguments/round_{round_num}_commercial_advocate_hardened.md",
        f"output/rulings/round_{round_num}_inquisitor_ruling.md",
        f"output/rulings/round_{round_num}_humanity_review_tech_advocate.md",
        f"output/rulings/round_{round_num}_humanity_review_commercial_advocate.md",
        "output/CHECKPOINT.json",
    ]

    continue_msg = "Press ENTER to generate final verdict" if is_final else f"Press ENTER to continue to Round {round_num + 1}"

    print(f"\n{'═'*54}")
    print(f"  ROUND {round_num} COMPLETE — Checkpoint saved.")
    print()
    print(f"  Scores after Round {round_num}:")
    print(f"    Tech Advocate:       {state.scores['tech_advocate']} pts  ({tech_delta:+d} this round)")
    print(f"    Commercial Advocate: {state.scores['commercial_advocate']} pts  ({comm_delta:+d} this round)")
    print()
    print(f"  Humanity scores this round:")
    print(f"    Tech:       {humanity_line('tech_advocate')}")
    print(f"    Commercial: {humanity_line('commercial_advocate')}")
    print()
    print(f"  Output files written:")
    for f in output_files:
        print(f"    ✓ {f}")
    print()
    print(f"  Inspect the output files above to confirm this round is valid.")
    print(f"  {continue_msg}, or Ctrl+C to stop cleanly.")
    print(f"{'═'*54}")

    input()


def run_debate(client: anthropic.Anthropic, state: DebateState, max_turns: int = 3) -> None:
    """
    Run the full V3 debate loop — 3 named rounds.
    Each round: research × 2 → inner monologue × 2 → Inquisitor + Humanity audits → backfill × 2 → round gate.
    Resumes automatically from the last completed checkpoint.
    """
    run_mode = os.environ.get("RUN_MODE", "api").lower()

    print(f"\n{'═'*60}")
    print(f"  RURAL RIVALRY: DATA CENTER vs. BUC-EE'S")
    print(f"  AI Socio-Economic Debate Simulation")
    if run_mode == "teams":
        print(f"  MODE: TEAMS (Claude subscription — $0 Anthropic API charges)")
        print(f"  Teammates write to output/ — spawn each round's team in a separate terminal")
    else:
        print(f"  MODE: API (Anthropic API — token charges apply)")
    print(f"{'═'*60}\n")

    active_rounds = DEBATE_ROUNDS[:max_turns]
    num_rounds = len(active_rounds)
    mayor_prompt_text = MAYOR_SYSTEM_PROMPT.replace("{MAX_TURNS}", str(num_rounds))

    resuming = bool(state.completed_phases)
    if resuming:
        print(f"\n  [Resume] Completed phases: {state.completed_phases}")

    # Shared conversation context visible to the Mayor — rebuilt from transcript on resume
    debate_history: list[dict] = []
    if resuming:
        for entry in state.transcript:
            debate_history.append({"agent": entry["agent"], "content": entry["content"]})

    def append_history(agent: str, content: str):
        debate_history.append({"agent": agent, "content": content})

    # ── Opening statement from Mayor ─────────────────────────────────────────
    if not state.phase_done("mayor_open"):
        first_round = active_rounds[0]
        mayor_intro, _ = call_agent(
            client,
            mayor_prompt_text,
            [{"role": "user", "content": (
                f"Open the debate. Introduce the two positions, the community context, "
                f"the scoring rules, and announce Round 1: '{first_round['name']}' — "
                f"Focus: {first_round['focus']}. "
                f"Tell both debaters that their survival depends on their final score."
            )}],
            label="MAYOR — Opening",
        )
        state.add_transcript_entry("mayor", "MAYOR", mayor_intro)
        append_history("mayor", mayor_intro)
        state.mark_phase_done("mayor_open", mayor_intro=mayor_intro)
    else:
        print("  [Resume] Skipping mayor_open (already done)")

    tech_last_arg = ""
    commercial_last_arg = ""

    for rnd in active_rounds:
        round_num = rnd["num"]
        topic = f"{rnd['name']} — {rnd['focus']}"
        state.turn = round_num

        print(f"\n\n{'#'*60}")
        print(f"  ROUND {round_num}: {rnd['name']}")
        print(f"  Focus: {rnd['focus']}")
        print(f"{'#'*60}")

        # ── Mayor introduces the round ────────────────────────────────────────
        phase_mayor = f"round_{round_num}_mayor"
        if not state.phase_done(phase_mayor):
            mayor_round_prompt = (
                f"Introduce Round {round_num} of {num_rounds}: '{rnd['name']}'. "
                f"Focus: {rnd['focus']}. "
                f"Current scores: {state.score_summary()}. "
                f"Call on the Tech Advocate to begin."
            )
            append_history("user", mayor_round_prompt)

            # Keep only the last 6 history entries to stay within token limits
            recent_history = debate_history[-6:]
            mayor_round_intro, _ = call_agent(
                client,
                mayor_prompt_text,
                [{"role": "assistant" if m["agent"] == "mayor" else "user", "content": m["content"]}
                 for m in recent_history],
                label=f"MAYOR — Round {round_num} Intro",
            )
            state.add_transcript_entry("mayor", "MAYOR", mayor_round_intro)
            append_history("mayor", mayor_round_intro)
            state.mark_phase_done(phase_mayor, mayor_round_intro=mayor_round_intro)
        else:
            print(f"  [Resume] Skipping {phase_mayor} (already done)")

        # ── Write Wave 1+2 prompt files (teams mode) ─────────────────────────
        # Write research + monologue prompts before research polling starts.
        # Wave 3 (audit) prompts are written after Wave 2 completes (below).
        if run_mode == "teams" and not state.phase_done(f"round_{round_num}_prompts_wave1"):
            write_prompt_files(
                round_num=round_num, topic=topic,
                tech_system_prompt=TECH_ADVOCATE_SYSTEM_PROMPT,
                commercial_system_prompt=COMMERCIAL_ADVOCATE_SYSTEM_PROMPT,
                tech_hardened=None, commercial_hardened=None,
                state=state,
            )
            print(f"\n  Round {round_num} Wave 1+2 prompt files written to prompts/")
            print(f"\n{'━'*54}")
            print(f"  ACTION REQUIRED: Spawn Round {round_num} Wave 1+2 agents")
            print(f"  Spawn prompt (Waves 1-2 only): prompts/round_{round_num}_SPAWN.md")
            print(f"  Copy that file's contents into your Claude CLI terminal.")
            print(f"{'━'*54}\n")
            state.mark_phase_done(f"round_{round_num}_prompts_wave1")

        # ── Tech Advocate research phase ──────────────────────────────────────
        phase_tech_research = f"round_{round_num}_tech_research"
        if not state.phase_done(phase_tech_research):
            tech_dossier = run_research_phase(
                client, "tech_advocate", TECH_ADVOCATE_SYSTEM_PROMPT, round_num, state,
            )
            state.mark_phase_done(phase_tech_research, tech_dossier=tech_dossier)
        else:
            tech_dossier = state.get_phase_output(phase_tech_research).get("tech_dossier", "")
            print(f"  [Resume] Skipping {phase_tech_research} (already done)")

        # ── Commercial Advocate research phase ────────────────────────────────
        phase_comm_research = f"round_{round_num}_commercial_research"
        if not state.phase_done(phase_comm_research):
            commercial_dossier = run_research_phase(
                client, "commercial_advocate", COMMERCIAL_ADVOCATE_SYSTEM_PROMPT, round_num, state,
            )
            state.mark_phase_done(phase_comm_research, commercial_dossier=commercial_dossier)
        else:
            commercial_dossier = state.get_phase_output(phase_comm_research).get("commercial_dossier", "")
            print(f"  [Resume] Skipping {phase_comm_research} (already done)")

        # ── Tech Advocate inner monologue ─────────────────────────────────────
        phase_tech = f"round_{round_num}_tech_monologue"
        if not state.phase_done(phase_tech):
            _, _, tech_hardened = run_inner_monologue(
                client,
                TECH_ADVOCATE_SYSTEM_PROMPT,
                "tech_advocate",
                topic,
                round_num,
                state.scores["tech_advocate"],
                commercial_last_arg,
                state,
                research_dossier=tech_dossier,
            )
            state.add_transcript_entry("tech_advocate", "TECH ADVOCATE", tech_hardened)
            append_history("tech_advocate", tech_hardened)
            state.mark_phase_done(phase_tech, tech_hardened=tech_hardened)
        else:
            tech_hardened = state.get_phase_output(phase_tech)["tech_hardened"]
            print(f"  [Resume] Skipping {phase_tech} (already done)")
        tech_last_arg = tech_hardened

        # ── Commercial Advocate inner monologue ───────────────────────────────
        phase_comm = f"round_{round_num}_commercial_monologue"
        if not state.phase_done(phase_comm):
            _, _, commercial_hardened = run_inner_monologue(
                client,
                COMMERCIAL_ADVOCATE_SYSTEM_PROMPT,
                "commercial_advocate",
                topic,
                round_num,
                state.scores["commercial_advocate"],
                tech_last_arg,
                state,
                research_dossier=commercial_dossier,
            )
            state.add_transcript_entry("commercial_advocate", "COMMERCIAL ADVOCATE", commercial_hardened)
            append_history("commercial_advocate", commercial_hardened)
            state.mark_phase_done(phase_comm, commercial_hardened=commercial_hardened)
        else:
            commercial_hardened = state.get_phase_output(phase_comm)["commercial_hardened"]
            print(f"  [Resume] Skipping {phase_comm} (already done)")
        commercial_last_arg = commercial_hardened

        # ── Inquisitor audits Tech Advocate ───────────────────────────────────
        phase_tech_audit = f"round_{round_num}_tech_audit"
        if not state.phase_done(phase_tech_audit):
            score_before_tech_audit = state.scores["tech_advocate"]
            if run_mode == "teams":
                prompt_file = PROMPTS_BASE / "audit" / f"round_{round_num}_inquisitor_prompt.md"
                response_path = OUTPUT_BASE / "rulings" / f"round_{round_num}_inquisitor_ruling.md"
                ruling_combined, _ = _call_agent_teams(
                    prompt_file, response_path,
                    label=f"INQUISITOR — Auditing Round {round_num}",
                )
                tech_ruling = ruling_combined
                tech_search_count = 0
            else:
                inquisitor_tech_prompt = (
                    f"Audit the Tech Advocate's statement from Round {round_num}:\n\n"
                    f"{tech_hardened}\n\n"
                    f"Search the web to verify their claims and sources. "
                    f"Issue your ruling using the exact format specified."
                )
                tech_ruling, tech_search_count = call_agent(
                    client,
                    INQUISITOR_SYSTEM_PROMPT,
                    [{"role": "user", "content": inquisitor_tech_prompt}],
                    use_web_search=True,
                    label=f"INQUISITOR — Auditing Tech Advocate Round {round_num}",
                )
            state.add_transcript_entry("inquisitor", "INQUISITOR", tech_ruling)
            state.record_search_queries("inquisitor", round_num, score_before_tech_audit, tech_search_count)
            tech_events = parse_inquisitor_scores(tech_ruling, "tech_advocate", state=state, round_num=round_num)
            for event in tech_events:
                state.add_score_event(event)
            state.mark_phase_done(phase_tech_audit, tech_ruling=tech_ruling,
                                   tech_events=[e.__dict__ for e in tech_events])
        else:
            cached = state.get_phase_output(phase_tech_audit)
            tech_ruling = cached["tech_ruling"]
            tech_events = [ScoringEvent(**e) for e in cached["tech_events"]]
            print(f"  [Resume] Skipping {phase_tech_audit} (already done)")

        # ── Inquisitor audits Commercial Advocate ─────────────────────────────
        # In teams mode the inquisitor writes both audits to a single file;
        # we re-read the same file and parse the commercial section from it.
        phase_comm_audit = f"round_{round_num}_commercial_audit"
        if not state.phase_done(phase_comm_audit):
            score_before_comm_audit = state.scores["commercial_advocate"]
            if run_mode == "teams":
                # Ruling file already written by the inquisitor teammate above
                response_path = OUTPUT_BASE / "rulings" / f"round_{round_num}_inquisitor_ruling.md"
                commercial_ruling = response_path.read_text()
                comm_search_count = 0
            else:
                inquisitor_commercial_prompt = (
                    f"Audit the Commercial Advocate's statement from Round {round_num}:\n\n"
                    f"{commercial_hardened}\n\n"
                    f"Search the web to verify their claims and sources. "
                    f"Issue your ruling using the exact format specified."
                )
                commercial_ruling, comm_search_count = call_agent(
                    client,
                    INQUISITOR_SYSTEM_PROMPT,
                    [{"role": "user", "content": inquisitor_commercial_prompt}],
                    use_web_search=True,
                    label=f"INQUISITOR — Auditing Commercial Advocate Round {round_num}",
                )
            state.add_transcript_entry("inquisitor", "INQUISITOR", commercial_ruling)
            state.record_search_queries("inquisitor", round_num, score_before_comm_audit, comm_search_count)
            commercial_events = parse_inquisitor_scores(commercial_ruling, "commercial_advocate", state=state, round_num=round_num)
            for event in commercial_events:
                state.add_score_event(event)
            state.mark_phase_done(phase_comm_audit, commercial_ruling=commercial_ruling,
                                   commercial_events=[e.__dict__ for e in commercial_events])
        else:
            cached = state.get_phase_output(phase_comm_audit)
            commercial_ruling = cached["commercial_ruling"]
            commercial_events = [ScoringEvent(**e) for e in cached["commercial_events"]]
            print(f"  [Resume] Skipping {phase_comm_audit} (already done)")

        # ── Write Wave 3 prompt files + spawn instruction (teams mode) ──────────
        # Done here — after both hardened theses exist — so audit prompt files
        # are ready before polling starts. Operator gets a separate spawn prompt.
        if run_mode == "teams" and not state.phase_done(f"round_{round_num}_prompts_wave3"):
            write_prompt_files(
                round_num=round_num, topic=topic,
                tech_system_prompt=TECH_ADVOCATE_SYSTEM_PROMPT,
                commercial_system_prompt=COMMERCIAL_ADVOCATE_SYSTEM_PROMPT,
                tech_hardened=tech_hardened,
                commercial_hardened=commercial_hardened,
                state=state,
            )
            print(f"\n  Round {round_num} Wave 3 prompt files written to prompts/")
            print(f"\n{'━'*54}")
            print(f"  ACTION REQUIRED: Spawn Round {round_num} Wave 3 agents")
            print(f"  Spawn prompt (Wave 3 audit): prompts/round_{round_num}_SPAWN.md")
            print(f"  Copy that file's contents into your Claude CLI terminal.")
            print(f"{'━'*54}\n")
            state.mark_phase_done(f"round_{round_num}_prompts_wave3")

        # ── Humanity Review Phase — runs in same Wave 3 as Inquisitor ─────────
        # Both Inquisitor and Humanity Reviewer read the same hardened theses.
        # In teams mode they are separate teammates in Wave 3 (truly parallel).
        # In API mode they run sequentially here — no dependency between them.
        phase_humanity = f"round_{round_num}_humanity"
        if not state.phase_done(phase_humanity):
            tech_review, comm_review = run_humanity_review(
                client, tech_hardened, commercial_hardened, round_num, state,
            )
            state.add_transcript_entry("humanity_reviewer", "HUMANITY REVIEWER", tech_review + "\n\n" + comm_review)
            state.mark_phase_done(phase_humanity)
        else:
            print(f"  [Resume] Skipping {phase_humanity} (already done)")

        # ── Backfill Phase (Wave 4) ────────────────────────────────────────────
        tech_rejected = [
            {"claim": e.claim, "source_url": e.source_url, "reasoning": e.reasoning}
            for e in tech_events if e.event_type == "hallucination"
        ]
        commercial_rejected = [
            {"claim": e.claim, "source_url": e.source_url, "reasoning": e.reasoning}
            for e in commercial_events if e.event_type == "hallucination"
        ]

        phase_backfill = f"round_{round_num}_backfill"
        if not state.phase_done(phase_backfill):
            print(f"\n{'~'*60}")
            print(f"  BACKFILL PHASE — Round {round_num}")
            print(f"{'~'*60}")

            # Write Wave 4 backfill prompt files before polling (teams mode)
            if run_mode == "teams":
                backfill_rejected = {
                    "tech_advocate": tech_rejected,
                    "commercial_advocate": commercial_rejected,
                }
                write_prompt_files(
                    round_num=round_num, topic=topic,
                    tech_system_prompt=TECH_ADVOCATE_SYSTEM_PROMPT,
                    commercial_system_prompt=COMMERCIAL_ADVOCATE_SYSTEM_PROMPT,
                    tech_hardened=tech_hardened,
                    commercial_hardened=commercial_hardened,
                    state=state,
                    backfill_rejected=backfill_rejected,
                )
                if tech_rejected or commercial_rejected:
                    print(f"\n{'━'*54}")
                    print(f"  ACTION REQUIRED: Spawn Round {round_num} Wave 4 backfill agents")
                    print(f"  Spawn prompt (Wave 4 backfill): prompts/round_{round_num}_SPAWN.md")
                    print(f"  Copy that file's contents into your Claude CLI terminal.")
                    print(f"{'━'*54}\n")

            run_backfill_phase(client, "tech_advocate", TECH_ADVOCATE_SYSTEM_PROMPT, tech_rejected, round_num, state)
            run_backfill_phase(client, "commercial_advocate", COMMERCIAL_ADVOCATE_SYSTEM_PROMPT, commercial_rejected, round_num, state)
            state.mark_phase_done(phase_backfill)
        else:
            print(f"  [Resume] Skipping {phase_backfill} (already done)")

        # ── Mayor reads scores ────────────────────────────────────────────────
        print(f"\n>>> {state.score_summary()}")

        # ── Round Gate ────────────────────────────────────────────────────────
        state.save_checkpoint()
        is_final_round = (round_num == len(active_rounds))
        _print_round_gate(round_num=round_num, state=state, is_final=is_final_round)

    # ── Final verdict from Mayor ──────────────────────────────────────────────
    winner = max(state.scores, key=state.scores.get)
    winner_label = "Tech Advocate (Data Center)" if winner == "tech_advocate" else "Commercial Advocate (Buc-ee's)"

    final_verdict_prompt = (
        f"The debate is complete. Final scores:\n"
        f"Tech Advocate: {state.scores['tech_advocate']} pts\n"
        f"Commercial Advocate: {state.scores['commercial_advocate']} pts\n\n"
        f"The winner by score is: {winner_label}.\n\n"
        f"Deliver your final verdict. Summarize why the winner's arguments were stronger "
        f"based on the verified evidence presented. Be theatrical but grounded in the scores."
    )

    final_verdict, _ = call_agent(
        client,
        mayor_prompt_text,
        [{"role": "user", "content": final_verdict_prompt}],
        label="MAYOR — Final Verdict",
    )
    state.add_transcript_entry("mayor", "MAYOR — FINAL VERDICT", final_verdict)
