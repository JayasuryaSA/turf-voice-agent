"""Single entry point: supervisor -> scoped booking / info / cancel subagents."""

from app.agents.subagents import build_supervisor, run_turn

__all__ = ["build_agent", "run_turn"]

build_agent = build_supervisor
