"""Admin voice preview: Gemini TTS audio, cached on disk."""

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from app.core.security import require_admin
from app.schemas.agent_config import VoiceId
from app.services import voice_preview

router = APIRouter(
    prefix="/admin/voice",
    tags=["admin-voice"],
    dependencies=[Depends(require_admin)],
)


class PreviewRequest(BaseModel):
    voice_id: VoiceId
    text: str = Field(min_length=1, max_length=1000, examples=["Hello from the turf agent."])


@router.post("/preview", summary="Generate cached voice preview audio")
async def preview_voice(payload: PreviewRequest) -> Response:
    audio, hit = await voice_preview.synthesize_preview(payload.voice_id, payload.text)
    return Response(
        content=audio,
        media_type="audio/wav",
        headers={"X-Cache": "HIT" if hit else "MISS", "Cache-Control": "no-store"},
    )
