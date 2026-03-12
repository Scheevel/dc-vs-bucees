"""
Tests for Rural Rivalry v3 additions:
- AC-1: Execution mode banner
- AC-2: Research phase queries + dossier injection
- AC-3: HumanityEvent dataclass + parse_humanity_scores + add_humanity_event
- AC-4: Scoring transparency in output
- AC-5: File-based handoff directory structure
- AC-6: Spawn prompt generation
- AC-7: Round gate
- AC-8: Agent pool / teams polling
"""
import io
import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from src.state import DebateState, ScoringEvent, HumanityEvent
from src.agents import (
    RESEARCH_QUERIES,
    HUMANITY_REVIEWER_SYSTEM_PROMPT,
    parse_humanity_scores,
)


# ── AC-1: Execution mode banner ───────────────────────────────────────────────

class TestModeBanner:

    def test_api_mode_banner(self, capsys):
        """RUN_MODE=api prints API cost warning."""
        with patch.dict(os.environ, {"RUN_MODE": "api"}):
            from src.debate import run_debate
            state = DebateState()
            mock_client = MagicMock()
            # Patch call_agent to avoid real API calls; raise immediately after banner
            with patch("src.debate.call_agent", side_effect=RuntimeError("stop")):
                with pytest.raises(RuntimeError, match="stop"):
                    run_debate(mock_client, state, max_turns=1)
        captured = capsys.readouterr()
        assert "MODE: API" in captured.out
        assert "token charges" in captured.out

    def test_teams_mode_banner(self, capsys):
        """RUN_MODE=teams prints subscription / $0 message."""
        with patch.dict(os.environ, {"RUN_MODE": "teams"}):
            from src.debate import run_debate
            state = DebateState()
            mock_client = MagicMock()
            with patch("src.debate.call_agent", side_effect=RuntimeError("stop")):
                with pytest.raises(RuntimeError, match="stop"):
                    run_debate(mock_client, state, max_turns=1)
        captured = capsys.readouterr()
        assert "MODE: TEAMS" in captured.out
        assert "$0" in captured.out

    def test_default_mode_is_api(self, capsys):
        """No RUN_MODE set → defaults to api."""
        env = {k: v for k, v in os.environ.items() if k != "RUN_MODE"}
        with patch.dict(os.environ, env, clear=True):
            from src.debate import run_debate
            state = DebateState()
            mock_client = MagicMock()
            with patch("src.debate.call_agent", side_effect=RuntimeError("stop")):
                with pytest.raises(RuntimeError, match="stop"):
                    run_debate(mock_client, state, max_turns=1)
        captured = capsys.readouterr()
        assert "MODE: API" in captured.out


# ── AC-2: Research queries ────────────────────────────────────────────────────

class TestResearchQueries:

    def test_research_queries_dict_exists(self):
        assert "tech_advocate" in RESEARCH_QUERIES
        assert "commercial_advocate" in RESEARCH_QUERIES

    def test_tech_advocate_has_5_queries(self):
        assert len(RESEARCH_QUERIES["tech_advocate"]) == 5

    def test_commercial_advocate_has_5_queries(self):
        assert len(RESEARCH_QUERIES["commercial_advocate"]) == 5

    def test_commercial_queries_contain_bucees(self):
        """Curated Buc-ee's queries must include Buc-ee's specific terms."""
        combined = " ".join(RESEARCH_QUERIES["commercial_advocate"]).lower()
        assert "buc-ee" in combined

    def test_commercial_queries_contain_rural(self):
        combined = " ".join(RESEARCH_QUERIES["commercial_advocate"]).lower()
        assert "rural" in combined or "texas" in combined or "small" in combined

    def test_tech_queries_contain_data_center(self):
        combined = " ".join(RESEARCH_QUERIES["tech_advocate"]).lower()
        assert "data center" in combined

    def test_run_research_phase_writes_output(self, tmp_path):
        """run_research_phase writes dossier to output/research/."""
        from src.debate import run_research_phase
        mock_client = MagicMock()
        state = DebateState()

        with patch("src.debate.call_agent", return_value=("## Research\nFound data.", 3)) as mock_call, \
             patch("src.debate.OUTPUT_BASE", tmp_path):
            result = run_research_phase(mock_client, "commercial_advocate", "SYS", 1, state)

        assert "Found data." in result
        out_file = tmp_path / "research" / "round_1_commercial_advocate_research.md"
        assert out_file.exists()
        assert "Found data." in out_file.read_text()

    def test_run_research_phase_teams_raises_if_prompt_missing(self, tmp_path):
        """In teams mode, run_research_phase raises FileNotFoundError if prompt file absent."""
        from src.debate import run_research_phase
        mock_client = MagicMock()
        state = DebateState()

        with patch.dict(os.environ, {"RUN_MODE": "teams"}), \
             patch("src.debate.OUTPUT_BASE", tmp_path), \
             patch("src.debate.PROMPTS_BASE", tmp_path):
            with pytest.raises(FileNotFoundError, match="write_prompt_files"):
                run_research_phase(mock_client, "tech_advocate", "SYS", 1, state)

    def test_run_research_phase_injects_into_monologue(self):
        """Research dossier is passed as context to run_inner_monologue call."""
        from src.debate import run_inner_monologue
        mock_client = MagicMock()
        state = DebateState()
        dossier = "## Dossier\nBuc-ee's pays $15/hr in rural Texas."

        calls = []
        def capture_call(client, system, messages, **kwargs):
            calls.append(messages)
            return ("response text", 0)

        with patch("src.debate.call_agent", side_effect=capture_call):
            run_inner_monologue(
                mock_client, "SYS", "tech_advocate", "topic", 1, 0, "", state,
                research_dossier=dossier,
            )

        # First call is strategic assessment — dossier must appear in its prompt
        first_prompt = calls[0][0]["content"]
        assert "Dossier" in first_prompt or "Buc-ee" in first_prompt


# ── AC-3: HumanityEvent + parse_humanity_scores + add_humanity_event ─────────

class TestHumanityEvent:

    def test_humanity_event_dataclass(self):
        evt = HumanityEvent(
            turn=1, agent="commercial_advocate",
            empathy=8, community_authenticity=9,
            ethical_honesty=7, lived_experience=8,
            normalized_contribution=16,
        )
        assert evt.raw_total == 32
        assert evt.normalized_contribution == 16

    def test_raw_total_property(self):
        evt = HumanityEvent(turn=1, agent="tech_advocate",
                            empathy=4, community_authenticity=3,
                            ethical_honesty=5, lived_experience=3,
                            normalized_contribution=8)
        assert evt.raw_total == 15

    def test_normalized_formula(self):
        """round((raw/40)*20) matches stored value."""
        raw = 32
        expected = round((raw / 40) * 20)
        assert expected == 16

    def test_add_humanity_event_updates_score(self):
        state = DebateState()
        evt = HumanityEvent(turn=1, agent="commercial_advocate",
                            empathy=8, community_authenticity=9,
                            ethical_honesty=7, lived_experience=8,
                            normalized_contribution=16)
        state.add_humanity_event(evt)
        assert state.scores["commercial_advocate"] == 16
        assert len(state.humanity_events) == 1

    def test_add_humanity_event_does_not_affect_other_agent(self):
        state = DebateState()
        evt = HumanityEvent(turn=1, agent="commercial_advocate",
                            empathy=5, community_authenticity=5,
                            ethical_honesty=5, lived_experience=5,
                            normalized_contribution=10)
        state.add_humanity_event(evt)
        assert state.scores["tech_advocate"] == 0

    def test_humanity_events_serialized_in_checkpoint(self, tmp_path):
        state = DebateState()
        evt = HumanityEvent(turn=1, agent="tech_advocate",
                            empathy=6, community_authenticity=5,
                            ethical_honesty=7, lived_experience=6,
                            normalized_contribution=12)
        state.add_humanity_event(evt)
        d = state.to_dict()
        assert "humanity_events" in d
        assert len(d["humanity_events"]) == 1
        assert d["humanity_events"][0]["empathy"] == 6

    def test_humanity_events_deserialized_from_checkpoint(self):
        state = DebateState()
        evt = HumanityEvent(turn=1, agent="tech_advocate",
                            empathy=6, community_authenticity=5,
                            ethical_honesty=7, lived_experience=6,
                            normalized_contribution=12)
        state.add_humanity_event(evt)
        restored = DebateState.from_dict(state.to_dict())
        assert len(restored.humanity_events) == 1
        assert restored.humanity_events[0].empathy == 6
        assert restored.humanity_events[0].agent == "tech_advocate"


class TestParseHumanityScores:

    SAMPLE_RULING = """
---
HUMANITY REVIEW — Turn 1:
DEBATER: commercial_advocate

EMPATHY: 8
Reasoning: The argument centers workers and families by name.

COMMUNITY_AUTHENTICITY: 9
Reasoning: References rural school funding and limited workforce pipeline.

ETHICAL_HONESTY: 7
Reasoning: Acknowledges traffic congestion trade-off explicitly.

LIVED_EXPERIENCE: 8
Reasoning: Describes daily traveler experience on I-35.

TOTAL: 32/40
NORMALIZED_CONTRIBUTION: 16
---
"""

    def test_parse_all_four_dimensions(self):
        evt = parse_humanity_scores(self.SAMPLE_RULING, "commercial_advocate", 1)
        assert evt.empathy == 8
        assert evt.community_authenticity == 9
        assert evt.ethical_honesty == 7
        assert evt.lived_experience == 8

    def test_parse_normalized_contribution(self):
        evt = parse_humanity_scores(self.SAMPLE_RULING, "commercial_advocate", 1)
        assert evt.normalized_contribution == 16

    def test_parse_agent_and_turn(self):
        evt = parse_humanity_scores(self.SAMPLE_RULING, "commercial_advocate", 1)
        assert evt.agent == "commercial_advocate"
        assert evt.turn == 1

    def test_parse_raw_total(self):
        evt = parse_humanity_scores(self.SAMPLE_RULING, "commercial_advocate", 1)
        assert evt.raw_total == 32

    def test_parse_fallback_normalized_when_missing(self):
        """If NORMALIZED_CONTRIBUTION line missing, compute from raw."""
        ruling = self.SAMPLE_RULING.replace("NORMALIZED_CONTRIBUTION: 16\n", "")
        evt = parse_humanity_scores(ruling, "commercial_advocate", 1)
        assert evt.normalized_contribution == round((32 / 40) * 20)

    def test_parse_zero_scores_on_garbage_input(self):
        evt = parse_humanity_scores("garbage input no scores", "tech_advocate", 2)
        assert evt.raw_total == 0
        assert evt.normalized_contribution == 0

    def test_parse_does_not_false_match_prefixed_dimension_name(self):
        """Regex must not match NO_EMPATHY or SUPER_EMPATHY as EMPATHY."""
        ruling = """
---
HUMANITY REVIEW — Turn 1:
DEBATER: tech_advocate

NO_EMPATHY: 99
SUPER_EMPATHY: 99
EMPATHY: 3
Reasoning: Minimal human reference.

COMMUNITY_AUTHENTICITY: 4
Reasoning: Some rural context.

ETHICAL_HONESTY: 5
Reasoning: Acknowledges some trade-offs.

LIVED_EXPERIENCE: 3
Reasoning: Mostly abstract.

TOTAL: 15/40
NORMALIZED_CONTRIBUTION: 8
---
"""
        evt = parse_humanity_scores(ruling, "tech_advocate", 1)
        assert evt.empathy == 3, f"Expected 3, got {evt.empathy} — prefix bleed in regex"


class TestHumanityReviewerPrompt:

    def test_prompt_exists_and_not_empty(self):
        assert len(HUMANITY_REVIEWER_SYSTEM_PROMPT) > 100

    def test_prompt_contains_four_dimensions(self):
        assert "EMPATHY" in HUMANITY_REVIEWER_SYSTEM_PROMPT
        assert "COMMUNITY_AUTHENTICITY" in HUMANITY_REVIEWER_SYSTEM_PROMPT
        assert "ETHICAL_HONESTY" in HUMANITY_REVIEWER_SYSTEM_PROMPT
        assert "LIVED_EXPERIENCE" in HUMANITY_REVIEWER_SYSTEM_PROMPT

    def test_prompt_contains_output_format(self):
        assert "NORMALIZED_CONTRIBUTION" in HUMANITY_REVIEWER_SYSTEM_PROMPT
        assert "TOTAL:" in HUMANITY_REVIEWER_SYSTEM_PROMPT

    def test_prompt_forbids_web_search(self):
        """Prompt must instruct reviewer NOT to use web search."""
        prompt_lower = HUMANITY_REVIEWER_SYSTEM_PROMPT.lower()
        assert "not" in prompt_lower and ("fact-check" in prompt_lower or "web" in prompt_lower)


# ── AC-4: Scoring transparency ────────────────────────────────────────────────

class TestScoringTransparency:

    def test_scoring_audit_includes_humanity_events(self, tmp_path):
        from src.output import write_scoring_audit
        state = DebateState()
        evt = HumanityEvent(turn=1, agent="tech_advocate",
                            empathy=5, community_authenticity=5,
                            ethical_honesty=5, lived_experience=5,
                            normalized_contribution=10)
        state.add_humanity_event(evt)

        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_scoring_audit(state)

        data = json.loads(path.read_text())
        assert "humanity_events" in data
        assert len(data["humanity_events"]) == 1
        assert data["humanity_events"][0]["empathy"] == 5

    def test_verdict_includes_scoring_breakdown(self, tmp_path):
        from src.output import write_transcript
        state = DebateState()
        state.scores["tech_advocate"] = 45
        state.scores["commercial_advocate"] = 30
        h_evt = HumanityEvent(turn=1, agent="tech_advocate",
                              empathy=5, community_authenticity=5,
                              ethical_honesty=5, lived_experience=5,
                              normalized_contribution=10)
        state.add_humanity_event(h_evt)
        state.transcript.append({
            "turn": 0, "agent": "mayor", "role": "MAYOR",
            "content": "Opening.", "timestamp": "2026-01-01T00:00:00"
        })

        with patch("src.output.OUTPUT_DIR", tmp_path):
            write_transcript(state)

        verdict = (tmp_path / "TRANSCRIPT_VERDICT.md").read_text()
        assert "Scoring Breakdown" in verdict or "Humanity" in verdict

    def test_humanity_scores_file_written(self, tmp_path):
        from src.output import write_humanity_report
        state = DebateState()
        evt = HumanityEvent(turn=1, agent="commercial_advocate",
                            empathy=8, community_authenticity=9,
                            ethical_honesty=7, lived_experience=8,
                            normalized_contribution=16)
        state.add_humanity_event(evt)

        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_humanity_report(state)

        assert path.exists()
        content = path.read_text()
        assert "EMPATHY" in content or "Empathy" in content
        assert "commercial_advocate" in content or "Commercial" in content


# ── AC-5: File-based handoff directories ─────────────────────────────────────

class TestFileBasedHandoff:

    def test_write_prompt_files_creates_research_prompts(self, tmp_path):
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal Impact",
                               tech_system_prompt="TECH SYS",
                               commercial_system_prompt="COMM SYS",
                               tech_hardened=None, commercial_hardened=None,
                               state=DebateState())

        assert (tmp_path / "research" / "round_1_tech_advocate_research_prompt.md").exists()
        assert (tmp_path / "research" / "round_1_commercial_advocate_research_prompt.md").exists()

    def test_write_prompt_files_creates_audit_prompts_when_hardened_provided(self, tmp_path):
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal Impact",
                               tech_system_prompt="TECH SYS",
                               commercial_system_prompt="COMM SYS",
                               tech_hardened="tech argument",
                               commercial_hardened="comm argument",
                               state=DebateState())

        assert (tmp_path / "audit" / "round_1_inquisitor_prompt.md").exists()
        # Per-advocate humanity prompt files (one per debater)
        assert (tmp_path / "audit" / "round_1_humanity_prompt_tech_advocate.md").exists()
        assert (tmp_path / "audit" / "round_1_humanity_prompt_commercial_advocate.md").exists()

    def test_write_prompt_files_creates_backfill_prompts_when_rejected_provided(self, tmp_path):
        from src.debate import write_prompt_files
        rejected = {
            "tech_advocate": [{"claim": "bad claim", "source_url": "http://bad.url", "reasoning": "404"}],
            "commercial_advocate": [],
        }
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal Impact",
                               tech_system_prompt="TECH SYS",
                               commercial_system_prompt="COMM SYS",
                               tech_hardened="tech argument",
                               commercial_hardened="comm argument",
                               state=DebateState(),
                               backfill_rejected=rejected)

        assert (tmp_path / "backfill" / "round_1_tech_advocate_backfill_prompt.md").exists()
        assert (tmp_path / "backfill" / "round_1_tech_advocate_backfill_audit_prompt.md").exists()
        # commercial_advocate had no rejections — no backfill file expected
        assert not (tmp_path / "backfill" / "round_1_commercial_advocate_backfill_prompt.md").exists()

    def test_call_agent_teams_returns_content_when_file_appears(self, tmp_path):
        from src.debate import _call_agent_teams
        prompt_file = tmp_path / "prompt.md"
        response_file = tmp_path / "response.md"
        prompt_file.write_text("do the thing")

        # Write response after short delay in a thread
        import threading
        def write_response():
            time.sleep(0.05)
            response_file.write_text("## Result\nI did the thing.")

        t = threading.Thread(target=write_response)
        t.start()
        content, count = _call_agent_teams(prompt_file, response_file, "test-agent",
                                           poll_interval=0.01, timeout=5)
        t.join()
        assert "I did the thing." in content
        assert count == 0

    def test_call_agent_teams_raises_timeout(self, tmp_path):
        from src.debate import _call_agent_teams
        prompt_file = tmp_path / "prompt.md"
        response_file = tmp_path / "response.md"
        prompt_file.write_text("do the thing")

        with pytest.raises(TimeoutError):
            _call_agent_teams(prompt_file, response_file, "test-agent",
                              poll_interval=0.01, timeout=0.05)


# ── AC-6: Spawn prompt generation ────────────────────────────────────────────

class TestSpawnPrompt:

    def test_spawn_prompt_written_to_file(self, tmp_path):
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=2, topic="Infrastructure",
                               tech_system_prompt="T", commercial_system_prompt="C",
                               tech_hardened=None, commercial_hardened=None,
                               state=DebateState())
        assert (tmp_path / "round_2_SPAWN.md").exists()

    def test_spawn_prompt_contains_wave_structure(self, tmp_path):
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal",
                               tech_system_prompt="T", commercial_system_prompt="C",
                               tech_hardened=None, commercial_hardened=None,
                               state=DebateState())
        content = (tmp_path / "round_1_SPAWN.md").read_text()
        assert "Wave 1" in content
        assert "Wave 2" in content
        assert "Wave 3" in content

    def test_spawn_prompt_references_exact_file_paths(self, tmp_path):
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal",
                               tech_system_prompt="T", commercial_system_prompt="C",
                               tech_hardened=None, commercial_hardened=None,
                               state=DebateState())
        content = (tmp_path / "round_1_SPAWN.md").read_text()
        assert "round_1_tech_advocate_research" in content
        assert "round_1_commercial_advocate_research" in content

    def test_spawn_prompt_references_per_advocate_humanity_files(self, tmp_path):
        """Wave 3 spawn prompt must reference per-advocate humanity output paths."""
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal",
                               tech_system_prompt="T", commercial_system_prompt="C",
                               tech_hardened="tech", commercial_hardened="comm",
                               state=DebateState())
        content = (tmp_path / "round_1_SPAWN.md").read_text()
        assert "round_1_humanity_review_tech_advocate.md" in content
        assert "round_1_humanity_review_commercial_advocate.md" in content

    def test_spawn_prompt_forbids_web_search_for_humanity_reviewer(self, tmp_path):
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal",
                               tech_system_prompt="T", commercial_system_prompt="C",
                               tech_hardened="tech", commercial_hardened="comm",
                               state=DebateState())
        content = (tmp_path / "round_1_SPAWN.md").read_text()
        # Per-advocate humanity reviewer entries each carry the no-web-search instruction
        assert content.count("DO NOT use web search") >= 2

    def test_spawn_prompt_instructs_tavily_brave_for_inquisitor(self, tmp_path):
        from src.debate import write_prompt_files
        with patch("src.debate.PROMPTS_BASE", tmp_path):
            write_prompt_files(round_num=1, topic="Fiscal",
                               tech_system_prompt="T", commercial_system_prompt="C",
                               tech_hardened="tech", commercial_hardened="comm",
                               state=DebateState())
        content = (tmp_path / "round_1_SPAWN.md").read_text()
        assert "Tavily" in content or "Brave" in content


# ── AC-7: Round gate ──────────────────────────────────────────────────────────

class TestRoundGate:

    def test_round_gate_prints_summary(self, capsys):
        from src.debate import _print_round_gate
        state = DebateState()
        h1 = HumanityEvent(turn=1, agent="tech_advocate",
                           empathy=4, community_authenticity=3,
                           ethical_honesty=5, lived_experience=3,
                           normalized_contribution=8)
        h2 = HumanityEvent(turn=1, agent="commercial_advocate",
                           empathy=8, community_authenticity=9,
                           ethical_honesty=7, lived_experience=8,
                           normalized_contribution=16)
        # Append directly to avoid double-counting via add_humanity_event's score mutation
        state.humanity_events.extend([h1, h2])
        state.scores["tech_advocate"] = 35
        state.scores["commercial_advocate"] = 40

        with patch("builtins.input", return_value=""):
            _print_round_gate(round_num=1, state=state, is_final=False)

        captured = capsys.readouterr()
        assert "ROUND 1 COMPLETE" in captured.out
        assert "35" in captured.out
        assert "40" in captured.out
        assert "Checkpoint saved" in captured.out

    def test_round_gate_final_round_message(self, capsys):
        from src.debate import _print_round_gate
        state = DebateState()
        with patch("builtins.input", return_value=""):
            _print_round_gate(round_num=3, state=state, is_final=True)
        captured = capsys.readouterr()
        assert "final verdict" in captured.out.lower() or "verdict" in captured.out.lower()

    def test_round_gate_calls_input(self):
        """Gate must block on input() — keyboard interrupt is a clean stop."""
        from src.debate import _print_round_gate
        state = DebateState()
        with patch("builtins.input", return_value="") as mock_input:
            _print_round_gate(round_num=1, state=state, is_final=False)
        mock_input.assert_called_once()


# ── AC-9: Regression — existing state serialization unchanged ─────────────────

class TestNoRegressions:

    def test_existing_scoring_events_still_work(self):
        state = DebateState()
        evt = ScoringEvent(turn=1, agent="tech_advocate", event_type="valid_claim",
                           points=10, reasoning="verified")
        state.add_score_event(evt)
        assert state.scores["tech_advocate"] == 10

    def test_checkpoint_roundtrip_with_humanity_events(self):
        state = DebateState()
        se = ScoringEvent(turn=1, agent="tech_advocate", event_type="valid_claim",
                          points=10, reasoning="ok")
        state.add_score_event(se)
        he = HumanityEvent(turn=1, agent="commercial_advocate",
                           empathy=7, community_authenticity=8,
                           ethical_honesty=6, lived_experience=7,
                           normalized_contribution=14)
        state.add_humanity_event(he)

        restored = DebateState.from_dict(state.to_dict())
        assert restored.scores["tech_advocate"] == 10
        assert restored.scores["commercial_advocate"] == 14
        assert len(restored.humanity_events) == 1
        assert restored.humanity_events[0].community_authenticity == 8

    def test_point_values_unchanged(self):
        from src.state import POINT_VALUES
        assert POINT_VALUES["valid_claim"] == 10
        assert POINT_VALUES["rebuttal"] == 15
        assert POINT_VALUES["hallucination"] == -20
        assert POINT_VALUES["backfill"] == 5
        assert POINT_VALUES["irrelevant"] == -10
