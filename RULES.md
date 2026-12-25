# RULES — AI Voice Agent (Python)

> Non-negotiable operating rules for this folder. These extend `D:\Office-2.0\CLAUDE.md` (which still applies) with Python/voice-specific additions.

---

## Hard limits (never override)

1. **Never commit.** No `git commit`, no `git push`, no history rewrites. The user commits themselves.
2. **Never start the next day unprompted.** When Day N is done, say so and stop. Wait for the user to say "start Day N+1".
3. **Soft-disable only.** Never `DELETE` a `Facility`, `Sport`, or `FacilitySport` row — flip `is_active=false`. Hard-delete is only for `KnowledgeDocument` (admin's own content with no referential history).
4. **Never write code on a day before briefing the user.** When the user says "start Day N" (or any wording that could mean it — "do day 3", "let's do day 5", etc.), the first reply is **the brief** — what you're going to build, in what order, what decisions are needed, how it'll be verified — and nothing else. No `Write` or `Edit` calls. Wait for an explicit yes ("go", "ok", "proceed", or "yes but change X"). If the user has questions or changes, address them and re-brief; still no code until a clear yes. Treat "start Day N" as *"brief me on Day N"*, never as *"start writing Day N"*.
5. **Never tick `PROGRESS.md`.** Only the user does, and only after reviewing. Finishing code ≠ permission.
6. **Never put the brain in two places.** Business logic lives in `app/services/`. The LiveKit voice worker uses tools that call FastAPI over HTTP — not SQLAlchemy directly.
7. **Never flip a booking to `confirmed` from the agent.** Only the Razorpay webhook does that, inside a transaction, after HMAC verification on the raw body.
8. **Never issue a refund from the agent.** It can only create a `RefundRequest`. A Telegram admin button is the trigger.
9. **Never impersonate a human.** When the caller asks for a person, when the supervisor's routing confidence drops below threshold, or after three clarification turns in a row, call `escalate_to_human` and speak the holding line. Don't improvise "I am a human" and don't fake a hold.
10. **Never read `.env`.** `.env.example` is the committed template. Add a `Read` deny rule in `.claude/settings.json` if one isn't there already.
11. **Kill what you spawn.** When a job, test, server, or command finishes, terminate every background process and child task you started (stray Python REPLs, pytest workers, dev servers, background shells) so they don't waste resources. Verify with a process listing before reporting done.

---

## The day-start ritual (what to do when the user says "start Day N")

The first reply is **the brief**, not code. Nothing in the project changes until the user approves.

Use this shape (keep it under one screen):

> **Day N — <title from ROADMAP>**
>
> **Why today matters:** one sentence (lift from `ROADMAP.md`).
>
> **Files I'll create, in order:**
> - `path/one.py` — what it does
> - `path/two.py` — what it does
> - …
>
> **Legacy I'll read first:** only on voice days (12–14, optionally 16). Write "none" on every other day.
>
> **What's NOT in scope today:** things that could look in-scope but aren't — call them out so we don't drift.
>
> **Decisions I need from you first** (if any):
> - …
>
> **How we'll verify ("Done when"):**
> - the exact command / curl / behaviour
>
> **Estimated turns of work after your go:** a rough count so you know what you're approving.
>
> Ready to proceed?

Then stop. Wait for the user's go.

- "go" / "yes" / "ok" / "proceed" / "do it" → `update_plan` with the day's steps and start building.
- "go but change X" → re-brief with the change, wait again.
- Questions → answer; re-brief if the plan shifted; still no code until explicit yes.
- "skip to coding" / "just start" → fine, but do the brief anyway and start building immediately after. The brief is the record, not a gate the user has to sit through.

---

## Standing conventions

- **Package manager:** `uv` only. `uv add`, `uv run`, `uv sync`. No `pip install` in docs or scripts.
- **Python version:** pinned in `.python-version` (use 3.12).
- **Config:** one `Settings` class in `app/core/config.py` loaded once; import it everywhere. Never read `os.environ` ad-hoc.
- **IDs:** everything is `id: int` (Postgres sequences) or `id: UUID` — pick per table and stay consistent. Public API returns `id`, not `pk` or `_id`.
- **Errors:** raise `app.core.errors.AppError(status, message, code)`. One exception handler in `main.py` turns them into HTTP responses. No per-route try/except noise.
- **Validation:** Pydantic v2 only. The schema is the single source of truth for both validation and response typing.
- **Secrets:** always env, never in code. SIP passwords and provider keys are encrypted at rest once introduced (`app/core/crypto.py`).
- **Webhooks:** the Razorpay route reads the raw body before any JSON parser. Use `Request.body()`, verify HMAC-SHA256 against `RAZORPAY_WEBHOOK_SECRET`, then parse.
- **Booking race:** capacity re-check + insert inside **one** transaction with `SELECT ... FOR UPDATE` on the slot row. Never check-then-insert.
- **Idempotency:** external-write endpoints (hold, pay, refund) accept an `Idempotency-Key` header and dedupe for 24h.
- **Logging:** structured JSON. Every request gets a `request_id`; it propagates into tool calls and voice-session logs. Log event names, not sentences.
- **Tracing:** every LLM call, every tool call, every STT/TTS stream is wrapped in an OpenTelemetry span — no exceptions. Spans export to Arize Phoenix locally. Tool-call spans carry redacted args; LLM spans carry token counts; voice spans carry `first_byte_ms`.
- **Tests:** `pytest -q` is the gate. Integration tests use a disposable Postgres (testcontainers or a docker-compose service).
- **Lint/type:** `ruff` + `mypy --strict` must be clean before a day is considered done.

---

## Dependencies and migrations (the user wants to learn these)

Never add a package or run a migration silently. Whenever one is needed, stop and show:

1. the exact command,
2. what it does and which files or tables it changes,
3. why we need it now.

Then let the user run it, and check the result together. Run it yourself only if the user says so.

- Covers `uv add`, `uv add --dev`, `uv remove`, and `alembic revision`, `upgrade`, `downgrade`.
- Walk the user through a generated migration file before it is applied.
- The day-start brief lists the packages and migrations that day will need.

---

## Voice-pipeline specifics

- **LiveKit worker is stateless.** All state goes to Postgres or Redis. A worker crash loses no booking.
- **Tool calls from the voice agent are HTTP calls** to `app/api/v1/*`. Not SQLAlchemy, not in-process imports of services.
- **Interim transcripts are for turn-taking only** — never trigger a tool call. Act on `final=True` transcripts.
- **TTS chunking:** send to TTS at punctuation boundaries with a minimum length (~40 chars). Don't wait for the whole LLM response. See `backend/utils/tts-chunker.js` for the heuristic.
- **Barge-in:** if the user starts speaking while the agent is talking, cancel the current TTS stream and the in-flight LLM call. LiveKit handles cancellation if you wire it right.
- **Latency budget:** aim for p95 under 1.2s from STT-final to first TTS byte. If a tool call pushes it past 2s, the tool needs to be made faster or pre-fetched.

---

## When to read the legacy Node code

- **Legacy is only for the voice pipeline.** Days 12–14 (Sarvam STT, Sarvam TTS + chunking, Gemini streaming) read specific files in `D:\Office-2.0\backend\services\sarvam\` and `services\gemini-live\` and `utils\tts-chunker.js` to understand the *stages* (VAD → STT → LLM → TTS). Read the stages, write Python idiomatically. Never port line-by-line.
- **For every other day (data model, booking engine, payments, Telegram, RAG, frontend, deploy) do not read legacy.** Build from the day's description in `ROADMAP.md` and the Python ecosystem's conventions. The Node models (Mongoose / Prisma JS) don't fit SQLAlchemy / Pydantic design cleanly, and copying their shape produces worse Python.
- Day 16 (telephony): the Twilio legacy is optional context only — we're using LiveKit SIP, not media-streams. Skip unless LiveKit docs leave a question open.
- When the Python ecosystem does something better (LiveKit SIP vs Twilio media-streams, LangGraph vs ad-hoc state machines), take the better path — don't preserve a legacy quirk.

---

## One-feature-at-a-time discipline

- Don't scaffold ten modules at once. Day N's build list is the day's scope.
- Explain before writing when the concept is new. "Understanding matters, not just working code" (from `D:\Office-2.0\CLAUDE.md`).
- Ask before destructive moves: dropping tables, editing a merged migration, deleting `alembic/versions/*`. Always add a new migration instead.

---

## Rename / rebrand

- Pick your API-key prefix once (legacy used `ic_`). Document it in `README.md`.
- Env-var prefix: `APP_` for ours, and the vendor name for others (`RAZORPAY_`, `TELEGRAM_`, `SARVAM_`, `GOOGLE_`, `LIVEKIT_`, `TWILIO_`). Never leak legacy brand strings.
