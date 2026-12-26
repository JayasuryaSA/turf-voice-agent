# CLAUDE.md — AI Voice Agent (Python)

> Loaded automatically when Claude Code is started from this folder.
> Everything in `D:\Office-2.0\CLAUDE.md` still applies — this file adds the Python-project specifics.

---

## Read before doing anything

1. **`ROADMAP.md`** — the 22-day plan. Each day lists why, what to learn, which legacy files to read, what to build, and how to verify. When the user says "start Day N", that's where you go.
2. **`RULES.md`** — hard limits and standing conventions for this folder.
3. **`PROGRESS.md`** — the "Now / Next" line. The user owns this file.

---

## Operating rules recap (full text in `RULES.md`)

- **No commits.** Ever.
- **Don't start the next day** unless the user says so.
- **Don't tick `PROGRESS.md`** yourself.
- **One brain, one place.** Business logic is in `app/services/`; the LiveKit voice worker calls FastAPI over HTTP, not SQLAlchemy.
- **Payment confirms the booking**, not the voice call.
- **Humans approve cancellations** via Telegram inline buttons.
- **Raw body on the webhook** route — before any JSON parser.
- **`SELECT ... FOR UPDATE`** on the slot row when holding; re-check capacity inside the transaction.
- **uv only.** No `pip install` in docs or scripts.
- **Kill what you spawn.** When a job finishes, terminate every background process/child task you started; verify none remain.

---

## The three folders (reminder from parent CLAUDE.md)

- `D:\Office-2.0\backend\` — legacy Node/Mongoose. **Read-only reference. Not used for the voice pipeline (Gemini-only stack, no Sarvam); only Day 18 (Exotel/SIP) may optionally glance at it.** Legacy concepts of `Turf`, `Lead`, `Tenant`, `Membership` are intentionally **not** ported — the Python project uses a single-admin single-location model with `Facility(kind)` + `FacilitySport`, caller phone/name inline on `Booking`.
- `D:\Office-2.0\AI-voiceagent-backend\` — the newer Node/TypeScript/Prisma rewrite. Reference only; same rule — not used for voice (Gemini-only), so don't open it.
- `D:\Office-2.0\AI-Voice-agent(python)\` — **this folder. All Python code goes here.** 22-day plan in `ROADMAP.md`.

---

## Shape of a day

When the user says "start Day N" (or any wording that could mean it):

1. Open `ROADMAP.md`, read Day N in full.
2. Read the "Legacy to read" files **only if the day lists them** — in practice, only Day 18 (Exotel/SIP, optional) does. Every other day builds from the day's description without legacy reference.
3. **Brief the user first.** Reply with the day-start brief (template in `RULES.md` → "The day-start ritual") — files, order, decisions, acceptance check, rough turn count. Then stop. **No `Write`, no `Edit` yet.**
4. **Wait for an explicit yes** ("go", "ok", "proceed", or "yes but change X"). If the user asks questions, answer and re-brief if the plan shifted. Still no code.
5. After approval: `mcp__ccd_turn__update_plan` with the day's steps, then build the listed files with the explanation-first discipline (`RULES.md` → "One-feature-at-a-time").
6. Run the "Done when" checks. Tell the user what was built, what works, what's left to verify.
7. **Stop.** Don't move to Day N+1. Don't commit. Don't tick `PROGRESS.md`.

---

## When writing voice code

- The voice stack is **Gemini/Google only** — LiveKit Google plugin for STT + TTS, Gemini for the brain. No Sarvam, and no legacy Node voice code to read; build from the LiveKit and Gemini docs and `ROADMAP.md`. Keep the stages in mind (VAD → STT → LLM → TTS → stream).
- LiveKit does more for you than a hand-rolled pipeline — use it. Don't rebuild what LiveKit already solves (VAD, turn detection, cancellation).
