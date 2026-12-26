"""Day 18: set up LiveKit to accept phone calls and hand them to the voice agent.

Run (safe to repeat):  uv run python -m app.telephony.livekit_sip

It makes two things in your LiveKit project:
  1. an inbound SIP trunk: where Exotel (or a softphone) sends the call, protected by a login
  2. a dispatch rule: gives each call its own room and asks for our named agent to answer it
"""

from __future__ import annotations

import asyncio
import secrets
import sys
from dataclasses import dataclass
from typing import Protocol

from livekit.api import (
    CreateSIPDispatchRuleRequest,
    CreateSIPInboundTrunkRequest,
    ListSIPDispatchRuleRequest,
    ListSIPDispatchRuleResponse,
    ListSIPInboundTrunkRequest,
    ListSIPInboundTrunkResponse,
    LiveKitAPI,
    RoomAgentDispatch,
    RoomConfiguration,
    SIPDispatchRule,
    SIPDispatchRuleIndividual,
    SIPDispatchRuleInfo,
    SIPInboundTrunkInfo,
)

from app.core.config import settings
from app.voice.agent import AGENT_NAME

TRUNK_NAME = "turf-voice-agent-inbound"
RULE_NAME = "turf-voice-agent-dispatch"
# Rooms are named <prefix><caller number><random suffix>, one per call.
ROOM_PREFIX = "call-"


class SipApi(Protocol):
    """The part of LiveKit's SIP service used here, so tests can pass a fake."""

    async def list_inbound_trunk(
        self, request: ListSIPInboundTrunkRequest, /
    ) -> ListSIPInboundTrunkResponse: ...

    async def create_inbound_trunk(
        self, request: CreateSIPInboundTrunkRequest, /
    ) -> SIPInboundTrunkInfo: ...

    async def update_inbound_trunk(
        self, trunk_id: str, trunk: SIPInboundTrunkInfo, /
    ) -> SIPInboundTrunkInfo: ...

    async def list_dispatch_rule(
        self, request: ListSIPDispatchRuleRequest, /
    ) -> ListSIPDispatchRuleResponse: ...

    async def create_dispatch_rule(
        self, request: CreateSIPDispatchRuleRequest, /
    ) -> SIPDispatchRuleInfo: ...

    async def update_dispatch_rule(
        self, rule_id: str, rule: SIPDispatchRuleInfo, /
    ) -> SIPDispatchRuleInfo: ...


@dataclass(frozen=True, slots=True)
class SipSetupResult:
    trunk_id: str
    rule_id: str
    created: bool  # False when both already existed and were only brought up to date


async def ensure_sip(sip: SipApi, *, username: str, password: str) -> SipSetupResult:
    """Create the trunk and dispatch rule, or update them if they exist (matched by name)."""
    if not username or not password:
        # An open trunk would let anyone who finds the address run up our speech and Gemini bill.
        raise ValueError("Set LIVEKIT_SIP_USERNAME and LIVEKIT_SIP_PASSWORD in .env first.")

    # numbers=[] accepts any called number; LiveKit allows that only with a login (set here).
    wanted_trunk = SIPInboundTrunkInfo(
        name=TRUNK_NAME, auth_username=username, auth_password=password
    )
    trunks = await sip.list_inbound_trunk(ListSIPInboundTrunkRequest())
    existing_trunk = next((t for t in trunks.items if t.name == TRUNK_NAME), None)
    if existing_trunk is None:
        trunk = await sip.create_inbound_trunk(CreateSIPInboundTrunkRequest(trunk=wanted_trunk))
    else:
        # Always update, not compare: LiveKit may not give the password back to check against.
        trunk = await sip.update_inbound_trunk(existing_trunk.sip_trunk_id, wanted_trunk)

    rules = await sip.list_dispatch_rule(ListSIPDispatchRuleRequest())
    existing_rule = next((r for r in rules.items if r.name == RULE_NAME), None)
    # shortcut: updates our named rule only; a rule someone else made for all trunks can still
    # win the match, so delete stray rules in the LiveKit console if calls land in the wrong room.
    wanted_rule = SIPDispatchRuleInfo(
        name=RULE_NAME,
        rule=SIPDispatchRule(
            dispatch_rule_individual=SIPDispatchRuleIndividual(room_prefix=ROOM_PREFIX)
        ),
        trunk_ids=[trunk.sip_trunk_id],
        room_config=RoomConfiguration(agents=[RoomAgentDispatch(agent_name=AGENT_NAME)]),
        # Visible, so the agent can read the caller's number from the call.
        hide_phone_number=False,
    )
    if existing_rule is None:
        rule = await sip.create_dispatch_rule(
            CreateSIPDispatchRuleRequest(
                name=wanted_rule.name,
                rule=wanted_rule.rule,
                trunk_ids=wanted_rule.trunk_ids,
                room_config=wanted_rule.room_config,
                hide_phone_number=wanted_rule.hide_phone_number,
            )
        )
    else:
        rule = await sip.update_dispatch_rule(existing_rule.sip_dispatch_rule_id, wanted_rule)

    return SipSetupResult(
        trunk_id=trunk.sip_trunk_id,
        rule_id=rule.sip_dispatch_rule_id,
        created=existing_trunk is None and existing_rule is None,
    )


async def _main() -> int:
    username = settings.livekit_sip_username
    password = settings.livekit_sip_password.get_secret_value()
    if not username or not password:
        print("Set LIVEKIT_SIP_USERNAME and LIVEKIT_SIP_PASSWORD in .env, then run this again.")
        suggestion = secrets.token_urlsafe(18)
        print(f"For example: LIVEKIT_SIP_USERNAME=turf  LIVEKIT_SIP_PASSWORD={suggestion}")
        return 1

    async with LiveKitAPI(
        settings.livekit_url.get_secret_value(),
        settings.livekit_api_key.get_secret_value(),
        settings.livekit_api_secret.get_secret_value(),
    ) as lkapi:
        result = await ensure_sip(lkapi.sip, username=username, password=password)

    print("created" if result.created else "already existed (updated, no duplicates)")
    print(f"  trunk: {result.trunk_id}")
    print(f"  rule:  {result.rule_id}  (calls -> rooms '{ROOM_PREFIX}…' -> agent '{AGENT_NAME}')")
    print(f"  login to give Exotel / your softphone: user '{username}' + your LIVEKIT_SIP_PASSWORD")
    print("  SIP address: copy it from the LiveKit console -> Telephony -> Configuration")
    print("  Wait a few seconds before the first call: LiveKit spreads changes to all regions.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main()))
