"""CLI sanity check: join a LiveKit room and list its participants.

Run with: uv run python -m scripts.livekit_cli_join --room turf-echo
Press Ctrl+C to leave.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import uuid4

# Allow `uv run python scripts/livekit_cli_join.py` when launched from project root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from livekit import api, rtc  # noqa: E402

from app.core.config import settings  # noqa: E402


def build_join_token(room: str, identity: str) -> str:
    token = api.AccessToken(
        settings.livekit_api_key.get_secret_value(),
        settings.livekit_api_secret.get_secret_value(),
    )
    token.with_identity(identity).with_name(identity).with_grants(
        api.VideoGrants(room_join=True, room=room)
    )
    return token.to_jwt()


async def join_room(room: str) -> None:
    token = build_join_token(room, f"cli-{uuid4().hex[:8]}")
    livekit_room = rtc.Room()
    await livekit_room.connect(settings.livekit_url.get_secret_value(), token)
    print(f"joined {room} as {livekit_room.local_participant.identity}")
    print("participants:", [p.identity for p in livekit_room.remote_participants.values()])
    try:
        await asyncio.Future()  # stay connected until Ctrl+C
    except asyncio.CancelledError:
        pass
    finally:
        await livekit_room.disconnect()


def main() -> None:
    parser = argparse.ArgumentParser(description="Join a LiveKit room to check credentials.")
    parser.add_argument("--room", default="turf-echo")
    parser.add_argument("--print-token", action="store_true", help="Print a join token and exit")
    args = parser.parse_args()
    if args.print_token:
        print(build_join_token(args.room, f"cli-{uuid4().hex[:8]}"))
        return
    try:
        asyncio.run(join_room(args.room))
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
