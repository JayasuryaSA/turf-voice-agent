"""Agent-facing entry point to the shared LangGraph brain (text + voice)."""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager

import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.agents.chat import run_turn
from app.agents.graph import build_postgres_checkpointer
from app.agents.localize import localize_reply
from app.agents.subagents.supervisor import SupervisorGraph, build_supervisor
from app.core.security import require_agent

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/agent", tags=["agent-brain"])
_supervisor: SupervisorGraph | None = None
_supervisor_lock = threading.Lock()
_locks_guard = threading.Lock()
_turn_locks: dict[str, tuple[threading.Lock, int]] = {}


class TurnRequest(BaseModel):
    thread_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=2000)
    # BCP-47 code the caller is speaking (e.g. "hi-IN"); the reply is translated into it.
    language: str | None = Field(default=None, max_length=16)
    # The caller's number from the phone call's caller ID; prefilled so the agent never asks.
    caller_phone: str | None = Field(default=None, max_length=20)


class TurnReply(BaseModel):
    reply: str
    hangup: bool = False
    # The reply asks the caller to confirm a booking; the next thing heard is probably "yes".
    confirming: bool = False


def get_supervisor() -> SupervisorGraph:
    """Reuse one compiled supervisor (and its connection-pooled checkpointer)."""
    global _supervisor
    with _supervisor_lock:
        if _supervisor is None:
            _supervisor = build_supervisor(checkpointer=build_postgres_checkpointer())
        return _supervisor


@contextmanager
def turn_lock(thread_id: str) -> Generator[None, None, None]:
    """Serialize overlapping turns on one call; different calls never block each other."""
    with _locks_guard:
        entry = _turn_locks.get(thread_id)
        if entry is None:
            entry = (threading.Lock(), 0)
        lock, waiters = entry
        _turn_locks[thread_id] = (lock, waiters + 1)
    try:
        with lock:
            yield
    finally:
        with _locks_guard:
            _, waiters = _turn_locks[thread_id]
            if waiters == 1:
                del _turn_locks[thread_id]
            else:
                _turn_locks[thread_id] = (lock, waiters - 1)


@router.post("/turn", response_model=TurnReply, dependencies=[Depends(require_agent)])
def agent_turn(payload: TurnRequest) -> TurnReply:
    started = time.perf_counter()
    with turn_lock(payload.thread_id):
        supervisor = get_supervisor()
        reply, _ = run_turn(
            supervisor,
            [],
            payload.text,
            thread_id=payload.thread_id,
            caller_phone=payload.caller_phone,
        )
        state = supervisor.get_state({"configurable": {"thread_id": payload.thread_id}})
    brain_ms = round((time.perf_counter() - started) * 1000)
    hangup = bool(state.values.get("hangup")) if state else False
    values = state.values if state else {}
    confirming = values.get("stage") == "confirm" and not values.get("done")
    localized = localize_reply(reply, payload.language)
    logger.info(
        "agent.turn",
        brain_ms=brain_ms,
        translate_ms=round((time.perf_counter() - started) * 1000) - brain_ms,
        route=state.values.get("route") if state else None,
        stage=state.values.get("stage") if state else None,
        hangup=hangup,
    )
    return TurnReply(reply=localized, hangup=hangup, confirming=confirming)
