"""
Rural Rivalry — AI Socio-Economic Debate
Entry point: python -m src.main
"""
import os
import sys
import anthropic
from dotenv import load_dotenv
from src.state import DebateState
from src.debate import run_debate
from src.output import write_all_outputs


def main():
    load_dotenv()

    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        print("ERROR: ANTHROPIC_API_KEY not set. Copy .env.example to .env and add your key.")
        sys.exit(1)

    max_turns = int(os.environ.get("DEBATE_ROUNDS", "3"))

    print("=" * 60)
    print("  RURAL RIVALRY: DATA CENTER vs. BUC-EE'S")
    print("  AI Socio-Economic Debate Simulation")
    print(f"  {max_turns} rounds | Advocates: haiku-4-5 | Inquisitor: sonnet-4-6")
    print("=" * 60)

    state = DebateState.load_checkpoint()
    if state:
        print(f"  Resuming from checkpoint ({len(state.completed_phases)} phases completed)")
    else:
        state = DebateState()
        print("  Starting fresh debate")
    print("=" * 60)

    client = anthropic.Anthropic(api_key=api_key)

    try:
        run_debate(client, state, max_turns=max_turns)
        DebateState.clear_checkpoint()
    except KeyboardInterrupt:
        print("\n\nDebate interrupted — writing partial outputs...")
    except Exception as e:
        print(f"\n\nError during debate: {e}")
        print("Writing partial outputs...")
        raise
    finally:
        paths = write_all_outputs(state)
        print(f"\nDebate complete. Outputs written to: output/")

    return paths


if __name__ == "__main__":
    main()
