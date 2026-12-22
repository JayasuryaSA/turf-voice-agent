"""Manual text chat for the Day 8 booking agent.

Run with: uv run python -m scripts.chat
Requires the FastAPI server running and GOOGLE_API_KEY in .env.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Allow `uv run python scripts/chat.py` when launched from project root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.chat import build_agent, run_turn  # noqa: E402


def main() -> None:
    agent = build_agent()
    messages: list[dict[str, str]] = []
    print("Turf agent chat. Type 'exit' to quit.")
    while True:
        try:
            user = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user or user.lower() in {"exit", "quit"}:
            break
        reply, messages = run_turn(agent, messages, user)
        print(f"agent> {reply}")


if __name__ == "__main__":
    main()
