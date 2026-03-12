"""
Tests for output.py V2 additions: write_inner_monologue, _build_per_turn_summary.
"""
import json
import pytest
from pathlib import Path
from unittest.mock import patch
from src.state import DebateState, ScoringEvent
from src.output import write_inner_monologue, write_scoring_audit, _build_per_turn_summary


def make_state_with_data() -> DebateState:
    state = DebateState()
    state.turn = 2

    state.add_monologue_entry(
        turn=1, agent="tech_advocate", score_before_turn=0,
        strategic_assessment="assess tech r1", draft_thesis="draft tech r1",
        critic_feedback="feedback tech r1", hardened_thesis="hardened tech r1",
        claims_dropped=1,
    )
    state.add_monologue_entry(
        turn=1, agent="commercial_advocate", score_before_turn=0,
        strategic_assessment="assess comm r1", draft_thesis="draft comm r1",
        critic_feedback="feedback comm r1", hardened_thesis="hardened comm r1",
        claims_dropped=0,
    )

    state.record_search_queries("inquisitor", 1, 0, 3)
    state.record_search_queries("inquisitor", 1, 0, 2)

    state.backfill_log.append({"turn": 1, "agent": "tech_advocate", "attempted": 1, "succeeded": 0})
    state.backfill_log.append({"turn": 1, "agent": "commercial_advocate", "attempted": 0, "succeeded": 0})

    state.add_score_event(ScoringEvent(
        turn=1, agent="tech_advocate", event_type="valid_claim", points=10, reasoning="ok"
    ))
    state.add_score_event(ScoringEvent(
        turn=1, agent="commercial_advocate", event_type="hallucination", points=-20, reasoning="bad"
    ))

    return state


class TestWriteInnerMonologue:

    def test_creates_file(self, tmp_path):
        state = make_state_with_data()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_inner_monologue(state)
        assert path.exists()

    def test_contains_both_agents(self, tmp_path):
        state = make_state_with_data()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_inner_monologue(state)
        content = path.read_text()
        assert "Tech Advocate" in content
        assert "Commercial Advocate" in content

    def test_contains_all_phases(self, tmp_path):
        state = make_state_with_data()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_inner_monologue(state)
        content = path.read_text()
        assert "Strategic Assessment" in content
        assert "Draft Thesis" in content
        assert "Critic Feedback" in content
        assert "Hardened Thesis" in content

    def test_claims_dropped_shown(self, tmp_path):
        state = make_state_with_data()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_inner_monologue(state)
        content = path.read_text()
        assert "Claims dropped in self-review: 1" in content

    def test_empty_monologue_log_produces_header_only(self, tmp_path):
        state = DebateState()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_inner_monologue(state)
        content = path.read_text()
        assert "Inner Monologue Log" in content


class TestBuildPerTurnSummary:

    def test_returns_list(self):
        state = make_state_with_data()
        result = _build_per_turn_summary(state)
        assert isinstance(result, list)

    def test_turn_1_present(self):
        state = make_state_with_data()
        result = _build_per_turn_summary(state)
        turns = [r["turn"] for r in result]
        assert 1 in turns

    def test_inquisitor_queries_summed(self):
        state = make_state_with_data()
        result = _build_per_turn_summary(state)
        turn1 = next(r for r in result if r["turn"] == 1)
        assert turn1.get("inquisitor_queries") == 5  # 3 + 2


class TestWriteScoringAuditV2:

    def test_search_telemetry_in_output(self, tmp_path):
        state = make_state_with_data()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_scoring_audit(state)
        audit = json.loads(path.read_text())
        assert "search_telemetry" in audit
        assert len(audit["search_telemetry"]["inquisitor"]) == 2

    def test_backfill_log_in_output(self, tmp_path):
        state = make_state_with_data()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_scoring_audit(state)
        audit = json.loads(path.read_text())
        assert "backfill_log" in audit
        assert len(audit["backfill_log"]) == 2

    def test_per_turn_summary_in_output(self, tmp_path):
        state = make_state_with_data()
        with patch("src.output.OUTPUT_DIR", tmp_path):
            path = write_scoring_audit(state)
        audit = json.loads(path.read_text())
        assert "per_turn_summary" in audit
        assert len(audit["per_turn_summary"]) >= 1
