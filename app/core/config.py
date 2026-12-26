"""One Settings object, loaded once at import. Nothing else reads os.environ."""

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # Real environment variables win over .env, so a server can override the file.
    # extra="ignore": .env lists keys for later days that have no field yet.
    model_config = SettingsConfigDict(env_file=_ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["dev", "prod"] = "dev"
    app_log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # No default on purpose: a missing database URL must stop the app at startup.
    # SecretStr keeps the password out of logs and tracebacks.
    app_database_url: SecretStr

    # Day 3: single-admin auth. No defaults — missing values must fail fast at startup.
    admin_email: str
    # bcrypt hash of the admin password (never the password itself).
    admin_password_hash: SecretStr
    # HS256 signing key for admin JWTs. Use a long random string.
    app_jwt_secret: SecretStr

    # Day 5 follow-up: shared secret for the LiveKit worker's HTTP tool calls.
    # Not a user credential — no default, so a missing key fails at startup.
    agent_api_key: SecretStr

    # Day 6: Razorpay test-mode credentials. No defaults — fail fast when missing.
    razorpay_key_id: SecretStr
    razorpay_key_secret: SecretStr
    # Verifies webhook signatures; set this to the secret configured in Razorpay.
    razorpay_webhook_secret: SecretStr

    # Day 7: Telegram bot for payment links + HITL approvals.
    telegram_bot_token: SecretStr
    telegram_admin_chat_id: int
    # Secret token Telegram sends in X-Telegram-Bot-Api-Secret-Token.
    telegram_webhook_secret: SecretStr

    # Day 8: text agent (Gemini) + where tool HTTP calls should go.
    google_api_key: SecretStr
    gemini_model: str = "gemini-3.5-flash-lite"
    app_base_url: str = "http://127.0.0.1:8000"

    # Day 13: Google Cloud credentials for LiveKit Google STT (not GOOGLE_API_KEY).
    google_application_credentials: str = ""
    # The STT language itself comes from the admin's Agent Settings, not from here.
    # True: also listen for the Hindi/English pair (e.g. Hinglish). Switch off if STT misbehaves.
    google_stt_mixed_language: bool = True

    # OpenWA: send payment/confirmation messages to customer WhatsApp.
    openwa_base_url: str = ""
    openwa_api_key: str = ""
    openwa_session_id: str = ""

    # Day 12: LiveKit Cloud transport. No defaults — fail fast when missing.
    livekit_url: SecretStr
    livekit_api_key: SecretStr
    livekit_api_secret: SecretStr

    # Day 18: phone calls. The SIP login protects the inbound trunk (blank until you set it, then
    # run `python -m app.telephony.livekit_sip`). Our own Exotel number is never the caller.
    livekit_sip_username: str = ""
    livekit_sip_password: SecretStr = SecretStr("")
    exotel_virtual_number: str = ""
    # Debug only: a folder to save each call's incoming audio to (callers' voices; delete after).
    voice_debug_audio_dir: str = ""


settings = Settings()
