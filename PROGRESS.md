# PROGRESS — Turf Booking Voice Agent (Python)

> **Only the user ticks boxes here.** Claude never edits this file unless explicitly told to, after review.
>
> **Now / Next line** (update at end of each day):
> - **Now:** (not started)
> - **Next:** Day 1 — Project skeleton, config, database connection

---

## Phase A — Foundations

- [ ] **Day 1** — Project skeleton: uv, FastAPI, settings, logging, async SQLAlchemy, Alembic, `/health`
- [ ] **Day 2** — Data model: admin(env), Sport, Facility(ground|court), FacilitySport, Slot (1-hour), Booking (caller inline, no party_size), Payment, RefundRequest, EscalationRequest, KnowledgeDocument, KnowledgeChunk, AgentConfig (voice/language/greeting); seed script

## Phase B — Booking engine

- [ ] **Day 3** — Availability service (capacity-aware, ground-time-exclusivity) + admin auth (env JWT)
- [ ] **Day 4** — Hold-in-transaction (`SELECT ... FOR UPDATE`), idempotency, concurrency test
- [ ] **Day 5** — REST layer: admin CRUD (facilities, sports, pricing, bookings, escalations, refunds) + public booking endpoints

## Phase C — Payments & Telegram

- [ ] **Day 6** — Razorpay payment links + webhook (raw body, HMAC verify), idempotent confirm
- [ ] **Day 7** — Telegram bot: payment-link delivery, refund HITL (Approve/Deny), escalation HITL (Reached out/Call later)

## Phase D — AI brain

- [ ] **Day 8** — LangChain tools + Gemini wiring; text-first agent books a slot from CLI
- [ ] **Day 9** — LangGraph state machine (greet → intent → collect → confirm → hold → pay → close)
- [ ] **Day 10** — Subagents: supervisor + booking + info + cancel + `escalation_policy` (confidence fallback + auto-escalate)

## Phase E — RAG

- [ ] **Day 11** — Admin knowledge base: upload (.txt/.md/.pdf), tagged chunking, async indexing, tag-filtered retrieval; `info_agent` answers with citations

## Phase F — Voice

- [ ] **Day 12** — LiveKit Agents hello-world (echo bot in the Playground)
- [ ] **Day 13** — Custom Sarvam STT plugin for LiveKit
- [ ] **Day 14** — Custom Sarvam TTS plugin (voice_id + language params from AgentConfig) + Gemini LLM + `/admin/voice/preview` with cached samples; full voice ring in the Playground
- [ ] **Day 15** — LangGraph brain wired into the voice agent; first end-to-end voice booking

## Phase G — Observability

- [ ] **Day 16** — OpenTelemetry instrumentation across STT/LLM/tool/TTS; Arize Phoenix local viewer
- [ ] **Day 17** — Cost + latency dashboard (`/admin/stats`): tokens, ₹/booking, p50/p95 per subagent

## Phase H — Telephony

- [ ] **Day 18** — Exotel Flow (Dial applet) → LiveKit SIP → same agent; book a slot by phone via `04447612643`

## Phase I — Evaluation

- [ ] **Day 19** — Eval harness: tool-call accuracy, routing accuracy, escalation P/R, RAG groundedness (retrieval@3, citation@1, entailment, abstention), WER, latency bench, safety/prompt-injection refusal rate

## Phase J — Frontend

- [ ] **Day 20** — Next.js admin dashboard (facilities, sports, pricing, bookings, escalations, KB upload, stats panel, **agent settings with voice preview + language + greeting override**) + public click-to-talk

## Phase K — Ship

- [ ] **Day 21** — Hardening: Dockerfile, docker-compose (api, worker, postgres+pgvector, phoenix, ngrok), rate limits, CI
- [ ] **Day 22** — Deploy (Railway/Fly + LiveKit Cloud + managed Postgres); record 90-second Loom; README with eval numbers; update resume

---

## Decisions log (append-only; add a one-liner on every notable choice)

- _(empty)_
