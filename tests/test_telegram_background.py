"""The caller is on the phone: escalation and cancel replies must not wait for Telegram."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import BackgroundTasks

from app.api.v1 import bookings as bookings_router
from app.api.v1.admin import escalations as escalations_router
from app.schemas.booking import CancelRequest
from app.schemas.escalation import EscalationCreate
from app.services import manage, telegram

ESCALATION = EscalationCreate(reason="Needs human", summary="Caller asked for help")


def _patch_escalation(
    monkeypatch: pytest.MonkeyPatch, log: list[str], *, telegram_down: bool = False
) -> Any:  # noqa: ANN401
    row = SimpleNamespace(id=uuid4())

    async def fake_create(session: object, **kwargs: object) -> Any:  # noqa: ANN401
        return row

    async def fake_send(*, escalation: object) -> Any:  # noqa: ANN401
        log.append("telegram sent")
        if telegram_down:
            raise ConnectionError("telegram unreachable")
        return SimpleNamespace(message_id=7)

    async def fake_record(model: object, row_id: object, message_id: int) -> None:
        log.append(f"saved {message_id}")

    monkeypatch.setattr(manage, "create_escalation", fake_create)
    monkeypatch.setattr(telegram, "send_escalation", fake_send)
    monkeypatch.setattr(escalations_router, "record_telegram_message", fake_record)
    return row


async def _create_escalation(log: list[str]) -> tuple[Any, list[str], BackgroundTasks]:  # noqa: ANN401
    background = BackgroundTasks()
    result = await escalations_router.create_escalation(
        ESCALATION, session=SimpleNamespace(), background=background  # type: ignore[arg-type]
    )
    return result, list(log), background


def test_escalation_reply_is_ready_before_telegram_is_called(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log: list[str] = []
    row = _patch_escalation(monkeypatch, log)

    async def run() -> tuple[Any, list[str]]:  # noqa: ANN401
        result, before, background = await _create_escalation(log)
        await background()
        return result, before

    result, before = asyncio.run(run())

    assert result is row
    assert before == []  # nothing had been sent when the reply was ready
    assert log == ["telegram sent", "saved 7"]


def test_escalation_stays_recorded_when_telegram_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    _patch_escalation(monkeypatch, log, telegram_down=True)

    async def run() -> None:
        _, _, background = await _create_escalation(log)
        await background()  # must not raise: the row is already saved

    asyncio.run(run())

    assert log == ["telegram sent"]  # and no message id was saved


def _patch_cancel(
    monkeypatch: pytest.MonkeyPatch, log: list[str], *, created: bool
) -> tuple[Any, Any]:  # noqa: ANN401
    refund, booking = SimpleNamespace(id=uuid4()), SimpleNamespace(id=uuid4())

    async def fake_request(session: object, **kwargs: object) -> tuple[Any, Any, bool]:  # noqa: ANN401
        return refund, booking, created

    async def fake_send(*, refund_request: object, booking: object) -> Any:  # noqa: ANN401
        log.append("telegram sent")
        return SimpleNamespace(message_id=9)

    async def fake_record(model: object, row_id: object, message_id: int) -> None:
        log.append(f"saved {message_id}")

    monkeypatch.setattr(bookings_router, "request_cancellation", fake_request)
    monkeypatch.setattr(telegram, "send_refund_approval", fake_send)
    monkeypatch.setattr(bookings_router, "record_telegram_message", fake_record)
    return refund, booking


def test_cancel_reply_is_ready_before_telegram_is_called(monkeypatch: pytest.MonkeyPatch) -> None:
    log: list[str] = []
    refund, _ = _patch_cancel(monkeypatch, log, created=True)

    async def run() -> tuple[Any, list[str]]:  # noqa: ANN401
        background = BackgroundTasks()
        result = await bookings_router.cancel_request(
            uuid4(),
            CancelRequest(reason="Plans changed"),
            session=SimpleNamespace(),  # type: ignore[arg-type]
            background=background,
        )
        before = list(log)
        await background()
        return result, before

    result, before = asyncio.run(run())

    assert result is refund
    assert before == []
    assert log == ["telegram sent", "saved 9"]


def test_repeating_a_cancel_request_does_not_message_the_admin_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log: list[str] = []
    _patch_cancel(monkeypatch, log, created=False)

    async def run() -> None:
        background = BackgroundTasks()
        await bookings_router.cancel_request(
            uuid4(),
            CancelRequest(reason="Plans changed"),
            session=SimpleNamespace(),  # type: ignore[arg-type]
            background=background,
        )
        await background()

    asyncio.run(run())

    assert log == []
