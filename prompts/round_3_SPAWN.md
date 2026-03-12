# Rural Rivalry v3 — Round 3 Team Spawn Prompt

CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1 must be set in ~/.claude/settings.json.
Tavily and Brave MCP servers must be active in your Claude Code MCP config (~/.claude/mcp.json).

Create an agent team for Rural Rivalry debate Round 3.
Spawn teammates in waves — do NOT start a wave until the previous wave is complete.

## Wave 1 — PARALLEL (Research Phase)

Spawn: tech-researcher, commercial-researcher

tech-researcher:
- Read prompt: prompts/research/round_3_tech_advocate_research_prompt.md
- Use Tavily/Brave MCP to run ALL searches listed in the prompt
- Write findings dossier to: output/research/round_3_tech_advocate_research.md
- Message lead when complete: "Wave 1 complete: tech_advocate"

commercial-researcher:
- Read prompt: prompts/research/round_3_commercial_advocate_research_prompt.md
- Use Tavily/Brave MCP to run ALL searches listed in the prompt
- Write findings dossier to: output/research/round_3_commercial_advocate_research.md
- Message lead when complete: "Wave 1 complete: commercial_advocate"

## Wave 2 — PARALLEL (Inner Monologue Phase) — START ONLY AFTER BOTH WAVE 1 COMPLETE

Spawn: tech-monologue, commercial-monologue

tech-monologue:
- Read research dossier: output/research/round_3_tech_advocate_research.md
- Read monologue prompt: prompts/monologue/round_3_tech_advocate_monologue_prompt.md
- Run 4-phase process: strategic assessment → draft thesis → critic review → hardened thesis
- Write hardened thesis ONLY to: output/arguments/round_3_tech_advocate_hardened.md
- Message lead when complete: "Wave 2 complete: tech_advocate"

commercial-monologue:
- Read research dossier: output/research/round_3_commercial_advocate_research.md
- Read monologue prompt: prompts/monologue/round_3_commercial_advocate_monologue_prompt.md
- Run 4-phase process: strategic assessment → draft thesis → critic review → hardened thesis
- Write hardened thesis ONLY to: output/arguments/round_3_commercial_advocate_hardened.md
- Message lead when complete: "Wave 2 complete: commercial_advocate"

## Wave 3 — PARALLEL (Audit Phase) — START ONLY AFTER BOTH WAVE 2 COMPLETE

Spawn: inquisitor, humanity-reviewer

inquisitor:
- Read tech hardened thesis: output/arguments/round_3_tech_advocate_hardened.md
- Read commercial hardened thesis: output/arguments/round_3_commercial_advocate_hardened.md
- Use Tavily/Brave MCP to verify all cited claims and URLs
- Read audit prompt: prompts/audit/round_3_inquisitor_prompt.md
- Write ruling to: output/rulings/round_3_inquisitor_ruling.md
- Message lead when complete: "Wave 3 complete: inquisitor"

humanity-reviewer-tech:
- Read tech hardened thesis: output/arguments/round_3_tech_advocate_hardened.md
- Read humanity prompt: prompts/audit/round_3_humanity_prompt_tech_advocate.md
- DO NOT use web search — this is pure evaluation of the argument text
- Write review to: output/rulings/round_3_humanity_review_tech_advocate.md
- Message lead when complete: "Wave 3 complete: humanity-reviewer-tech_advocate"

humanity-reviewer-commercial:
- Read commercial hardened thesis: output/arguments/round_3_commercial_advocate_hardened.md
- Read humanity prompt: prompts/audit/round_3_humanity_prompt_commercial_advocate.md
- DO NOT use web search — this is pure evaluation of the argument text
- Write review to: output/rulings/round_3_humanity_review_commercial_advocate.md
- Message lead when complete: "Wave 3 complete: humanity-reviewer-commercial_advocate"

## Coordination Rules
- Wave 1 agents run in parallel
- Wave 2 starts ONLY after BOTH Wave 1 agents message complete
- Wave 3 starts ONLY after BOTH Wave 2 agents message complete
- Wave 4 starts ONLY after ALL Wave 3 agents message complete (if applicable)
- After all waves complete, message the lead: "ROUND 3 COMPLETE"
