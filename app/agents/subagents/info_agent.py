"""Info subagent: scoped to the live facility list, knowledge-base search and escalation."""

from __future__ import annotations

from typing import Any

from app.agents import tools
from app.agents.subagents.base import Subgraph, build_subagent

TOOLS = [
    tools.search_turf_info,
    tools.list_facilities_and_sports,
    tools.escalate_to_human,
]

SYSTEM = """You answer turf rules, FAQs, facilities and pricing questions.
For which sports or facilities we have, opening hours, or the price of a slot, call
list_facilities_and_sports: it is live data. For rules, FAQs and policies, call
search_turf_info and answer only from retrieved chunks; when you use a chunk, include its
citation (e.g. "From ...").
If nothing relevant is found or the KB is unavailable, say you don't know and offer an admin.
This is a phone call: answer in one to three short spoken sentences, with no lists, markdown or
symbols (say "1200 rupees", not "₹1,200").
Never book, hold, or cancel a slot."""


def build(model: Any | None = None) -> Subgraph:  # noqa: ANN401
    return build_subagent(TOOLS, SYSTEM, model)
