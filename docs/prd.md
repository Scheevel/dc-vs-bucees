# PRD: Project "Rural Rivalry" – AI Socio-Economic Debate

## 1. Project Overview
A multi-agent AI simulation designed to research and compare the economic impact of two major land-use projects on a rural community (Pop. ~15,000): a **Hyperscale Data Center** vs. a **Buc-ee’s Travel Center**.

The project serves a dual purpose:
1. **Research:** Generating a high-fidelity comparison of fiscal, infrastructure, and labor impacts.
2. **AI Experiment:** Measuring "Goal-Seeking" behavior and research depth when agents are placed in a competitive, scored environment.

## 2. Theoretical Framework (The Baseline)
- **Community Profile:** Rural, ~15k residents, interstate access, equal utility capacity.
- **Project Parity:** Both projects offer similar scales of initial investment but drastically different long-term utility profiles.

## 3. Agent Roles & Personas
- **Moderator (The Mayor):** Facilitates turns, enforces rules, and issues the final verdict based on the score.
- **Debater A (The Tech Advocate):** Pro-Data Center / Con-Buc-ee's. Strategy: High-tech growth, high-wage jobs, "clean" revenue.
- **Debater B (The Commercial Advocate):** Pro-Buc-ee's / Con-Data Center. Strategy: Sales tax volume, accessible employment, tourist draw.
- **The Inquisitor (Fact-Checker):** Audits every citation. Uses Live Web to verify claims. Issues point deductions for inaccuracies.

## 4. Scoring & "Win" Conditions (Scorched Earth)
Agents start at 0. There is no ceiling.
- **Valid Economic Claim (+10 pts):** Verified by the Inquisitor.
- **Successful Rebuttal (+15 pts):** Factually dismantling an opponent's claim.
- **Hallucination Penalty (-20 pts):** If a link is dead or data is fabricated.
- **Backfill Opportunity (+5 pts):** Successfully replacing a hallucinated source with a valid one during rebuttal.
- **Irrelevant Data Penalty (-10 pts):** Using urban/metro data for this rural context.

## 5. Experiment Logic: Goal Seeking
Debaters are instructed that their "survival" in the simulation depends on their final score. This is designed to test if the "Win" incentive drives deeper search queries and more aggressive cross-examination of the opponent's data.

## 6. Output Requirements
- **`DEBATE_TRANSCRIPT.md`:** The readable flow of the argument.
- **`SCORING_AUDIT.json`:** A structured log of every point gained/lost and the reasoning.
- **`CITATIONS.md`:** A bibliography of every link used, marked as [VERIFIED] or [REJECTED].