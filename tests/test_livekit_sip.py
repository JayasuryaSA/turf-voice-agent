"""Day 18: the LiveKit SIP setup script is safe to run twice (fake LiveKit, no network)."""

from __future__ import annotations

import asyncio

import pytest
from livekit.api import (
    CreateSIPDispatchRuleRequest,
    CreateSIPInboundTrunkRequest,
    ListSIPDispatchRuleRequest,
    ListSIPDispatchRuleResponse,
    ListSIPInboundTrunkRequest,
    ListSIPInboundTrunkResponse,
    SIPDispatchRuleInfo,
    SIPInboundTrunkInfo,
)

from app.telephony.livekit_sip import ROOM_PREFIX, ensure_sip
from app.voice.agent import AGENT_NAME


class FakeSip:
    """The few SipService calls the script makes, kept in memory."""

    def __init__(self) -> None:
        self.trunks: list[SIPInboundTrunkInfo] = []
        self.rules: list[SIPDispatchRuleInfo] = []

    async def list_inbound_trunk(
        self, request: ListSIPInboundTrunkRequest, /
    ) -> ListSIPInboundTrunkResponse:
        return ListSIPInboundTrunkResponse(items=self.trunks)

    async def create_inbound_trunk(
        self, request: CreateSIPInboundTrunkRequest, /
    ) -> SIPInboundTrunkInfo:
        trunk = SIPInboundTrunkInfo()
        trunk.CopyFrom(request.trunk)
        trunk.sip_trunk_id = f"ST_{len(self.trunks) + 1}"
        self.trunks.append(trunk)
        return trunk

    async def update_inbound_trunk(
        self, trunk_id: str, trunk: SIPInboundTrunkInfo, /
    ) -> SIPInboundTrunkInfo:
        stored = next(t for t in self.trunks if t.sip_trunk_id == trunk_id)
        stored.CopyFrom(trunk)
        stored.sip_trunk_id = trunk_id
        return stored

    async def list_dispatch_rule(
        self, request: ListSIPDispatchRuleRequest, /
    ) -> ListSIPDispatchRuleResponse:
        return ListSIPDispatchRuleResponse(items=self.rules)

    async def create_dispatch_rule(
        self, request: CreateSIPDispatchRuleRequest, /
    ) -> SIPDispatchRuleInfo:
        rule = SIPDispatchRuleInfo(
            sip_dispatch_rule_id=f"SDR_{len(self.rules) + 1}",
            rule=request.rule,
            trunk_ids=request.trunk_ids,
            name=request.name,
            room_config=request.room_config,
            hide_phone_number=request.hide_phone_number,
        )
        self.rules.append(rule)
        return rule

    async def update_dispatch_rule(
        self, rule_id: str, rule: SIPDispatchRuleInfo, /
    ) -> SIPDispatchRuleInfo:
        stored = next(r for r in self.rules if r.sip_dispatch_rule_id == rule_id)
        stored.CopyFrom(rule)
        stored.sip_dispatch_rule_id = rule_id
        return stored


def test_first_run_creates_a_password_protected_trunk_and_a_rule_that_names_our_agent() -> None:
    sip = FakeSip()
    result = asyncio.run(ensure_sip(sip, username="turf", password="s3cret"))

    assert len(sip.trunks) == 1 and len(sip.rules) == 1
    trunk, rule = sip.trunks[0], sip.rules[0]
    assert (trunk.auth_username, trunk.auth_password) == ("turf", "s3cret")
    assert list(trunk.numbers) == []  # any called number: a softphone can dial anything
    assert list(rule.trunk_ids) == [trunk.sip_trunk_id]
    assert rule.rule.dispatch_rule_individual.room_prefix == ROOM_PREFIX
    # A named agent only starts when the rule asks for it; otherwise callers hear silence.
    assert [a.agent_name for a in rule.room_config.agents] == [AGENT_NAME]
    # Hiding the number would hide it from the agent too.
    assert rule.hide_phone_number is False
    assert (result.trunk_id, result.rule_id, result.created) == (
        trunk.sip_trunk_id,
        rule.sip_dispatch_rule_id,
        True,
    )


def test_second_run_reuses_the_same_trunk_and_rule() -> None:
    sip = FakeSip()
    first = asyncio.run(ensure_sip(sip, username="turf", password="s3cret"))
    second = asyncio.run(ensure_sip(sip, username="turf", password="s3cret"))

    assert len(sip.trunks) == 1 and len(sip.rules) == 1
    assert (second.trunk_id, second.rule_id) == (first.trunk_id, first.rule_id)
    assert second.created is False


def test_a_changed_password_is_pushed_to_the_existing_trunk() -> None:
    sip = FakeSip()
    asyncio.run(ensure_sip(sip, username="turf", password="old"))
    asyncio.run(ensure_sip(sip, username="turf", password="new"))

    assert len(sip.trunks) == 1
    assert sip.trunks[0].auth_password == "new"


@pytest.mark.parametrize(("username", "password"), [("", "x"), ("turf", ""), ("", "")])
def test_refuses_to_open_an_unprotected_trunk(username: str, password: str) -> None:
    sip = FakeSip()
    with pytest.raises(ValueError, match="LIVEKIT_SIP_USERNAME"):
        asyncio.run(ensure_sip(sip, username=username, password=password))
    assert sip.trunks == [] and sip.rules == []
