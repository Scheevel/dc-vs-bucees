"""
Tests for DebateState V2 additions: monologue_log, search_telemetry, backfill_log.
"""
from src.state import DebateState, ScoringEvent


class TestDebateStateV2:

    def test_monologue_log_default_empty(self):
        state = DebateState()
        assert state.monologue_log == []

    def test_add_monologue_entry(self):
        state = DebateState()
        state.add_monologue_entry(
            turn=1,
            agent="tech_advocate",
            score_before_turn=0,
            strategic_assessment="assess",
            draft_thesis="draft",
            critic_feedback="feedback",
            hardened_thesis="hardened",
            claims_dropped=2,
        )
        assert len(state.monologue_log) == 1
        entry = state.monologue_log[0]
        assert entry["turn"] == 1
        assert entry["agent"] == "tech_advocate"
        assert entry["claims_dropped"] == 2
        assert entry["hardened_thesis"] == "hardened"

    def test_search_telemetry_default_keys(self):
        state = DebateState()
        assert "tech_advocate" in state.search_telemetry
        assert "commercial_advocate" in state.search_telemetry
        assert "inquisitor" in state.search_telemetry
        assert state.search_telemetry["inquisitor"] == []

    def test_record_search_queries(self):
        state = DebateState()
        state.record_search_queries("inquisitor", turn=1, score_before_turn=0, queries_performed=4)
        assert len(state.search_telemetry["inquisitor"]) == 1
        record = state.search_telemetry["inquisitor"][0]
        assert record["turn"] == 1
        assert record["queries_performed"] == 4

    def test_record_search_queries_unknown_agent_ignored(self):
        state = DebateState()
        state.record_search_queries("mayor", turn=1, score_before_turn=0, queries_performed=3)
        # "mayor" not in telemetry dict — should not raise, just no-op
        assert "mayor" not in state.search_telemetry

    def test_backfill_log_default_empty(self):
        state = DebateState()
        assert state.backfill_log == []

    def test_backfill_log_manual_append(self):
        state = DebateState()
        state.backfill_log.append({"turn": 1, "agent": "tech_advocate", "attempted": 2, "succeeded": 1})
        assert state.backfill_log[0]["succeeded"] == 1

    def test_scores_still_work(self):
        state = DebateState()
        state.add_score_event(ScoringEvent(
            turn=1, agent="tech_advocate", event_type="valid_claim",
            points=10, reasoning="test"
        ))
        assert state.scores["tech_advocate"] == 10

    def test_multiple_monologue_entries_same_round_different_agents(self):
        state = DebateState()
        for agent in ["tech_advocate", "commercial_advocate"]:
            state.add_monologue_entry(
                turn=1, agent=agent, score_before_turn=0,
                strategic_assessment="s", draft_thesis="d",
                critic_feedback="c", hardened_thesis="h",
            )
        assert len(state.monologue_log) == 2
        agents = [e["agent"] for e in state.monologue_log]
        assert "tech_advocate" in agents
        assert "commercial_advocate" in agents
