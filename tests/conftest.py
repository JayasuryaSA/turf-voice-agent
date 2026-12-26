"""Test defaults. Runs before test modules are collected.

Sets required env vars that app.core.config reads at import time, without
overriding any real values already present in the environment.
"""

import os

from passlib.context import CryptContext

# Test-only credentials (never real). Hash is generated at import time so tests
# don't depend on a hand-crafted string.
TEST_ADMIN_EMAIL = "admin@example.com"
TEST_ADMIN_PASSWORD = "test-password"
TEST_ADMIN_PASSWORD_HASH = CryptContext(schemes=["bcrypt"], deprecated="auto").hash(
    TEST_ADMIN_PASSWORD
)
TEST_AGENT_KEY = "test-agent-key-not-for-prod"
TEST_RAZORPAY_KEY_ID = "rzp_test_key"
TEST_RAZORPAY_KEY_SECRET = "rzp_test_secret"
TEST_RAZORPAY_WEBHOOK_SECRET = "test-webhook-secret"
TEST_TELEGRAM_BOT_TOKEN = "123456:test-telegram-token"
TEST_TELEGRAM_ADMIN_CHAT_ID = "999001"
TEST_TELEGRAM_WEBHOOK_SECRET = "test-telegram-webhook-secret"
TEST_GOOGLE_API_KEY = "test-google-api-key"
TEST_LIVEKIT_URL = "wss://test.livekit.cloud"
TEST_LIVEKIT_API_KEY = "APItestkey"
TEST_LIVEKIT_API_SECRET = "test-livekit-secret-not-for-prod-123456"

os.environ.setdefault("APP_DATABASE_URL", "postgresql+asyncpg://turf:turf@127.0.0.1:5432/turf")
os.environ.setdefault("ADMIN_EMAIL", TEST_ADMIN_EMAIL)
os.environ.setdefault("ADMIN_PASSWORD_HASH", TEST_ADMIN_PASSWORD_HASH)
os.environ.setdefault("APP_JWT_SECRET", "test-jwt-secret-not-for-prod")
os.environ.setdefault("AGENT_API_KEY", TEST_AGENT_KEY)
os.environ.setdefault("RAZORPAY_KEY_ID", TEST_RAZORPAY_KEY_ID)
os.environ.setdefault("RAZORPAY_KEY_SECRET", TEST_RAZORPAY_KEY_SECRET)
os.environ.setdefault("RAZORPAY_WEBHOOK_SECRET", TEST_RAZORPAY_WEBHOOK_SECRET)
os.environ.setdefault("TELEGRAM_BOT_TOKEN", TEST_TELEGRAM_BOT_TOKEN)
os.environ.setdefault("TELEGRAM_ADMIN_CHAT_ID", TEST_TELEGRAM_ADMIN_CHAT_ID)
os.environ.setdefault("TELEGRAM_WEBHOOK_SECRET", TEST_TELEGRAM_WEBHOOK_SECRET)
os.environ.setdefault("GOOGLE_API_KEY", TEST_GOOGLE_API_KEY)
os.environ.setdefault("OPENWA_BASE_URL", "")
os.environ.setdefault("OPENWA_API_KEY", "")
os.environ.setdefault("OPENWA_SESSION_ID", "")
os.environ.setdefault("LIVEKIT_URL", TEST_LIVEKIT_URL)
os.environ.setdefault("LIVEKIT_API_KEY", TEST_LIVEKIT_API_KEY)
os.environ.setdefault("LIVEKIT_API_SECRET", TEST_LIVEKIT_API_SECRET)
