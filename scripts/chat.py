"""Manual text chat for the Day 9 booking agent.

Run with: uv run python -m scripts.chat
Requires the FastAPI server running and GOOGLE_API_KEY in .env.
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

# Allow `uv run python scripts/chat.py` when launched from project root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.chat import build_agent, run_turn  # noqa: E402
from app.agents.graph import build_postgres_checkpointer  # noqa: E402


def main() -> None:
    checkpointer = build_postgres_checkpointer()
    agent = build_agent(checkpointer=checkpointer)
    messages: list[dict[str, str]] = []
    thread_id = f"cli-{uuid4().hex[:8]}"
    print("Turf agent chat. Type 'exit' to quit.")
    while True:
        try:
            user = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user or user.lower() in {"exit", "quit"}:
            break
        reply, messages = run_turn(agent, messages, user, thread_id=thread_id)
        print(f"agent> {reply}")


if __name__ == "__main__":
    main()
