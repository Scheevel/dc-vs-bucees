"""
Tests for parse_inquisitor_scores() — the V1 bug fix.
"""
import pytest
from src.debate import parse_inquisitor_scores
from src.state import DebateState


# ── Sample Inquisitor ruling texts ──────────────────────────────────────────

RULING_V1_FORMAT = """
INQUISITOR RULING — Turn 1:
DEBATER: tech_advocate

CLAIMS AUDITED:
- Claim: "Data centers create 200 high-wage jobs"
  Source: https://example.com/datacenter-jobs
  Verdict: VERIFIED
  Reasoning: Source accessible, data consistent with rural hyperscale deployments.
  Points: +10

- Claim: "Property tax revenue averages $15M per year"
  Source: https://fake-url-404.org/data
  Verdict: REJECTED
  Reasoning: URL returns 404, no data to support claim.
  Points: -20

TOTAL POINTS THIS TURN: -10
"""

RULING_V2_FORMAT = """
INQUISITOR RULING — Turn 2:
DEBATER: commercial_advocate

CLAIMS AUDITED:
- Claim: "Buc-ee's generates $30M in annual sales tax"
  Source: https://bucees-tax-study.com/rural
  Verdict: VERIFIED
  Points: +10
  Reasoning: Source verified, data applicable to rural context.

- Claim: "250 full-time jobs with benefits"
  Source: none
  Verdict: UNVERIFIED
  Points: 0
  Reasoning: No source provided, claim directionally plausible but unverifiable.

TOTAL POINTS THIS TURN: 10
"""

RULING_IRRELEVANT = """
INQUISITOR RULING — Turn 3:
DEBATER: tech_advocate

CLAIMS AUDITED:
- Claim: "Northern Virginia data centers employ 50000 people"
  Source: https://nvtc.org/report
  Verdict: IRRELEVANT_CONTEXT
  Points: -10
  Reasoning: Data is from a major metro area, not applicable to 15k rural community.

TOTAL POINTS THIS TURN: -10
"""

RULING_NO_TURN_NUMBER = """
INQUISITOR RULING — Turn X:
DEBATER: tech_advocate

CLAIMS AUDITED:
- Claim: "Some claim here"
  Source: https://validurl.com/source
  Verdict: VERIFIED
  Points: +10
  Reasoning: Verified by search.

TOTAL POINTS THIS TURN: 10
"""


# ── Tests ────────────────────────────────────────────────────────────────────

class TestParseInquisitorScores:

    def test_v1_format_reasoning_before_points(self):
        """V1 bug: Reasoning appears before Points — parser must still extract."""
        events = parse_inquisitor_scores(RULING_V1_FORMAT, "tech_advocate", round_num=1)
        assert len(events) == 2

    def test_verified_claim_event_type(self):
        events = parse_inquisitor_scores(RULING_V1_FORMAT, "tech_advocate", round_num=1)
        verified = [e for e in events if e.source_status == "VERIFIED"]
        assert len(verified) == 1
        assert verified[0].event_type == "valid_claim"
        assert verified[0].points == 10

    def test_rejected_claim_event_type(self):
        events = parse_inquisitor_scores(RULING_V1_FORMAT, "tech_advocate", round_num=1)
        rejected = [e for e in events if e.source_status == "REJECTED"]
        assert len(rejected) == 1
        assert rejected[0].event_type == "hallucination"
        assert rejected[0].points == -20

    def test_unverified_skipped(self):
        """UNVERIFIED verdicts produce no scoring events."""
        events = parse_inquisitor_scores(RULING_V2_FORMAT, "commercial_advocate", round_num=2)
        unverified = [e for e in events if e.source_status == "UNVERIFIED"]
        assert len(unverified) == 0

    def test_v2_format_points_before_reasoning(self):
        """V2 format: Points before Reasoning — parser handles both orders."""
        events = parse_inquisitor_scores(RULING_V2_FORMAT, "commercial_advocate", round_num=2)
        assert len(events) == 1
        assert events[0].points == 10
        assert events[0].source_status == "VERIFIED"

    def test_irrelevant_context_event_type(self):
        events = parse_inquisitor_scores(RULING_IRRELEVANT, "tech_advocate", round_num=3)
        assert len(events) == 1
        assert events[0].event_type == "irrelevant"
        assert events[0].points == -10

    def test_turn_extracted_from_text(self):
        events = parse_inquisitor_scores(RULING_V1_FORMAT, "tech_advocate", round_num=99)
        # Should extract Turn 1 from text, not use round_num fallback
        assert events[0].turn == 1

    def test_round_num_fallback_when_no_turn(self):
        """When Turn N not parseable, use round_num parameter."""
        events = parse_inquisitor_scores(RULING_NO_TURN_NUMBER, "tech_advocate", round_num=5)
        assert events[0].turn == 5

    def test_agent_key_assigned(self):
        events = parse_inquisitor_scores(RULING_V1_FORMAT, "tech_advocate", round_num=1)
        for e in events:
            assert e.agent == "tech_advocate"

    def test_citation_registered_with_state(self):
        """URLs extracted from verified/rejected claims are added to state.citations."""
        state = DebateState()
        parse_inquisitor_scores(RULING_V1_FORMAT, "tech_advocate", state=state, round_num=1)

        assert "https://example.com/datacenter-jobs" in state.citations
        assert state.citations["https://example.com/datacenter-jobs"].status == "VERIFIED"

    def test_rejected_citation_registered_with_state(self):
        state = DebateState()
        parse_inquisitor_scores(RULING_V1_FORMAT, "tech_advocate", state=state, round_num=1)

        assert "https://fake-url-404.org/data" in state.citations
        c = state.citations["https://fake-url-404.org/data"]
        assert c.status == "REJECTED"
        assert len(c.rejection_reason) > 0

    def test_non_http_source_not_added_to_citations(self):
        """'none' and similar non-URL sources are not registered as citations."""
        state = DebateState()
        parse_inquisitor_scores(RULING_V2_FORMAT, "commercial_advocate", state=state, round_num=2)
        # The unverified claim has source "none" — should not appear
        assert "none" not in state.citations

    def test_event_type_override(self):
        """event_type_override forces all events to that type (backfill use case)."""
        events = parse_inquisitor_scores(
            RULING_V2_FORMAT, "commercial_advocate", round_num=2, event_type_override="backfill"
        )
        for e in events:
            assert e.event_type == "backfill"

    def test_empty_ruling_returns_empty_list(self):
        events = parse_inquisitor_scores("No claims here.", "tech_advocate", round_num=1)
        assert events == []

    def test_claim_text_truncated_to_200(self):
        long_claim = "x" * 300
        ruling = f"""
INQUISITOR RULING — Turn 1:
DEBATER: tech_advocate

CLAIMS AUDITED:
- Claim: "{long_claim}"
  Source: https://valid.com/source
  Verdict: VERIFIED
  Points: +10
  Reasoning: Verified.

TOTAL POINTS THIS TURN: 10
"""
        events = parse_inquisitor_scores(ruling, "tech_advocate", round_num=1)
        assert len(events[0].claim) == 200
