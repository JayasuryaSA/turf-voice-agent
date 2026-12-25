"""Info subagent: scoped to knowledge-base search and escalation."""

from __future__ import annotations

from typing import Any

from app.agents import tools
from app.agents.subagents.base import Subgraph, build_subagent

TOOLS = [
    tools.search_turf_info,
    tools.escalate_to_human,
]

SYSTEM = """You answer turf rules, FAQs, facilities and pricing questions using search_turf_info.
Answer only from retrieved chunks. When you use a chunk, include its citation (e.g. "From ...").
If nothing relevant is found or the KB is unavailable, say you don't know and offer an admin.
Never book, hold, or cancel a slot."""


def build(model: Any | None = None) -> Subgraph:  # noqa: ANN401
    return build_subagent(TOOLS, SYSTEM, model)
