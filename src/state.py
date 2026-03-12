"""
Shared debate state — scores, transcript, and citations.
"""
import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class ScoringEvent:
    turn: int
    agent: str
    event_type: str  # "valid_claim", "rebuttal", "hallucination", "backfill", "irrelevant"
    points: int
    reasoning: str
    claim: str = ""
    source_url: str = ""
    source_status: str = ""  # "VERIFIED", "REJECTED", "UNVERIFIED"


@dataclass
class HumanityEvent:
    turn: int
    agent: str
    empathy: int
    community_authenticity: int
    ethical_honesty: int
    lived_experience: int
    normalized_contribution: int  # round((raw_total/40) * 20)

    @property
    def raw_total(self) -> int:
        return self.empathy + self.community_authenticity + self.ethical_honesty + self.lived_experience


@dataclass
class Citation:
    url: str
    claimed_by: str
    status: str = "UNVERIFIED"  # "VERIFIED" | "REJECTED"
    rejection_reason: str = ""


CHECKPOINT_PATH = Path(__file__).parent.parent / "output" / "CHECKPOINT.json"

# Checkpoint phase keys (in execution order per round):
#   "mayor_open"                     — one-time opening statement
#   "round_{n}_mayor"                — mayor round intro
#   "round_{n}_tech_monologue"       — tech advocate inner monologue
#   "round_{n}_commercial_monologue" — commercial advocate inner monologue
#   "round_{n}_tech_audit"           — inquisitor audits tech
#   "round_{n}_commercial_audit"     — inquisitor audits commercial
#   "round_{n}_backfill"             — both backfill phases
#   "mayor_verdict"                  — final verdict


@dataclass
class DebateState:
    turn: int = 0
    scores: dict = field(default_factory=lambda: {
        "tech_advocate": 0,
        "commercial_advocate": 0,
    })
    transcript: list[dict] = field(default_factory=list)
    scoring_events: list[ScoringEvent] = field(default_factory=list)
    citations: dict[str, Citation] = field(default_factory=dict)  # url -> Citation
    started_at: str = field(default_factory=lambda: datetime.now().isoformat())
    monologue_log: list[dict] = field(default_factory=list)
    search_telemetry: dict = field(default_factory=lambda: {
        "tech_advocate": [],
        "commercial_advocate": [],
        "inquisitor": [],
    })
    backfill_log: list[dict] = field(default_factory=list)
    completed_phases: list[str] = field(default_factory=list)
    # Per-round cached outputs for resume (keyed by phase name)
    phase_outputs: dict = field(default_factory=dict)
    humanity_events: list[HumanityEvent] = field(default_factory=list)

    def phase_done(self, phase: str) -> bool:
        return phase in self.completed_phases

    def mark_phase_done(self, phase: str, **outputs):
        if phase not in self.completed_phases:
            self.completed_phases.append(phase)
        if outputs:
            self.phase_outputs[phase] = outputs
        self.save_checkpoint()

    def get_phase_output(self, phase: str) -> dict:
        return self.phase_outputs.get(phase, {})

    def save_checkpoint(self):
        CHECKPOINT_PATH.parent.mkdir(exist_ok=True)
        CHECKPOINT_PATH.write_text(json.dumps(self.to_dict(), indent=2))

    def to_dict(self) -> dict:
        return {
            "turn": self.turn,
            "scores": self.scores,
            "transcript": self.transcript,
            "scoring_events": [
                {
                    "turn": e.turn, "agent": e.agent, "event_type": e.event_type,
                    "points": e.points, "reasoning": e.reasoning,
                    "claim": e.claim, "source_url": e.source_url, "source_status": e.source_status,
                }
                for e in self.scoring_events
            ],
            "citations": {
                url: {"url": c.url, "claimed_by": c.claimed_by, "status": c.status, "rejection_reason": c.rejection_reason}
                for url, c in self.citations.items()
            },
            "started_at": self.started_at,
            "monologue_log": self.monologue_log,
            "search_telemetry": self.search_telemetry,
            "backfill_log": self.backfill_log,
            "completed_phases": self.completed_phases,
            "phase_outputs": self.phase_outputs,
            "humanity_events": [
                {
                    "turn": e.turn, "agent": e.agent,
                    "empathy": e.empathy,
                    "community_authenticity": e.community_authenticity,
                    "ethical_honesty": e.ethical_honesty,
                    "lived_experience": e.lived_experience,
                    "normalized_contribution": e.normalized_contribution,
                }
                for e in self.humanity_events
            ],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DebateState":
        state = cls(
            turn=d["turn"],
            scores=d["scores"],
            transcript=d["transcript"],
            started_at=d["started_at"],
            monologue_log=d["monologue_log"],
            search_telemetry=d["search_telemetry"],
            backfill_log=d["backfill_log"],
            completed_phases=d.get("completed_phases", []),
            phase_outputs=d.get("phase_outputs", {}),
        )
        state.scoring_events = [
            ScoringEvent(**e) for e in d["scoring_events"]
        ]
        state.citations = {
            url: Citation(**c) for url, c in d["citations"].items()
        }
        state.humanity_events = [
            HumanityEvent(**e) for e in d.get("humanity_events", [])
        ]
        return state

    @classmethod
    def load_checkpoint(cls) -> "DebateState | None":
        if CHECKPOINT_PATH.exists():
            return cls.from_dict(json.loads(CHECKPOINT_PATH.read_text()))
        return None

    @classmethod
    def clear_checkpoint(cls):
        if CHECKPOINT_PATH.exists():
            CHECKPOINT_PATH.unlink()

    def add_transcript_entry(self, agent: str, role_label: str, content: str):
        self.transcript.append({
            "turn": self.turn,
            "agent": agent,
            "role": role_label,
            "content": content,
            "timestamp": datetime.now().isoformat(),
        })

    def add_score_event(self, event: ScoringEvent):
        self.scoring_events.append(event)
        if event.agent in self.scores:
            self.scores[event.agent] += event.points

    def add_humanity_event(self, event: HumanityEvent):
        self.humanity_events.append(event)
        if event.agent in self.scores:
            self.scores[event.agent] += event.normalized_contribution

    def add_citation(self, url: str, claimed_by: str) -> Citation:
        if url not in self.citations:
            self.citations[url] = Citation(url=url, claimed_by=claimed_by)
        return self.citations[url]

    def verify_citation(self, url: str, status: str, reason: str = ""):
        if url in self.citations:
            self.citations[url].status = status
            self.citations[url].rejection_reason = reason

    def score_summary(self) -> str:
        return (
            f"CURRENT SCORES — "
            f"Tech Advocate: {self.scores['tech_advocate']} pts | "
            f"Commercial Advocate: {self.scores['commercial_advocate']} pts"
        )

    def add_monologue_entry(
        self,
        turn: int,
        agent: str,
        score_before_turn: int,
        strategic_assessment: str,
        draft_thesis: str,
        critic_feedback: str,
        hardened_thesis: str,
        claims_dropped: int = 0,
    ) -> None:
        self.monologue_log.append({
            "turn": turn,
            "agent": agent,
            "score_before_turn": score_before_turn,
            "strategic_assessment": strategic_assessment,
            "draft_thesis": draft_thesis,
            "critic_feedback": critic_feedback,
            "hardened_thesis": hardened_thesis,
            "claims_dropped": claims_dropped,
        })

    def record_search_queries(self, agent: str, turn: int, score_before_turn: int, queries_performed: int) -> None:
        if agent in self.search_telemetry:
            self.search_telemetry[agent].append({
                "turn": turn,
                "score_before_turn": score_before_turn,
                "queries_performed": queries_performed,
            })


POINT_VALUES = {
    "valid_claim": 10,
    "rebuttal": 15,
    "hallucination": -20,
    "backfill": 5,
    "irrelevant": -10,
}
