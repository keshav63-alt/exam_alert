# Kiro Project Plan — AI-Powered B.Tech Exam Alert Telegram Bot

## Problem Statement

Build a personal Python backend that monitors official B.Tech entrance exam
registration announcements for all 9 exams (plus user-addable exams), extracts
facts with Groq LLM, verifies them against official sources, stores everything
in Supabase Postgres, and delivers verified Telegram alerts to one chat — with
a smart bot that remembers your sister's watchlist, tracks which exams she has
applied to, and resolves conversational follow-ups.

---

## Requirements

- Monitor all 9 exams at launch; user can add more via Telegram chat
- All external services are ready (Supabase, Groq, Tavily, Telegram bot token)
- Full conversational memory: persistent watchlist, application tracking,
  notification suppression, follow-up resolution
- One comprehensive scan of all watched exams every 7 days; focused scans are manual
- Reminders at 7, 3, and 1 day before verified deadlines
- Only verified announcements trigger alerts — never unverified or LLM-guessed data
- Single-user, backend-only, runs as a long-lived process on a VPS

---

## Background

**Current state:** Phase 1 scaffold exists but is flat/exploratory. We treat it
as scratch work and rebuild with proper package structure.

**Stack:** Python 3.11+, uv, Pydantic v2, SQLAlchemy 2.x, Alembic, Supabase
Postgres, Tavily SDK, Groq API, python-telegram-bot, APScheduler

**Architecture flow:**

```
APScheduler (7d comprehensive scan)
  └── Monitoring Orchestrator
        └── Exam Config + Query Builder
              └── Tavily Search
                    └── Tavily Extract (if snippets thin)
                          └── Groq LLM Extraction (Pydantic schemas)
                                └── Verification Engine (domain + evidence + date)
                                      └── Supabase Repository (upsert + dedup + events)
                                            └── Notification Eligibility Check
                                                  (watchlist + application status)
                                                        └── Telegram Bot (alerts + reminders)

Telegram Incoming Message
  └── Groq Intent Parser
        └── Deterministic Handler (watchlist / app status / queries)
              └── Supabase Repository
```

---

## Task Breakdown

---

### Task 1: Project Restructure and Settings

**Objective:** Tear down the flat `app/` files and rebuild the proper package
structure. Wire up `config.py` with pydantic-settings reading all env vars.
Add all missing dependencies to `pyproject.toml`.

**Implementation guidance:**

- Create all empty packages: `core/`, `exams/`, `search/`, `intelligence/`,
  `verification/`, `database/`, `services/`, `notifications/`, `scheduler/`
- `config.py` reads: `TAVILY_API_KEY`, `GROQ_API_KEY`, `GROQ_MODEL`,
  `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `SUPABASE_DB_URL`,
  `FULL_SCAN_INTERVAL_DAYS`, `EXAM_CYCLE`,
  `TIMEZONE`, `LOG_LEVEL`
- Add `settings.require("KEY")` helper that raises a clear error if a secret
  is missing at runtime
- Add `core/logging.py` with structured logging that redacts secret values
- Add `core/exceptions.py` with base exception classes
- Add missing deps to `pyproject.toml`: `sqlalchemy`, `alembic`, `asyncpg`,
  `groq`, `python-telegram-bot`, `apscheduler`, `httpx`, `python-dotenv`

**Tests:** settings loads correctly from `.env.example` defaults; `require()`
raises on missing key; logger does not leak secret values.

**Demo:** `uv run python -m app.main` starts without error and prints loaded
config (secrets redacted).

---

### Task 2: Exam Configuration and Query Builder

**Objective:** Build `app/exams/exams.yaml` with all 9 exams fully configured
and `exam_config.py` + `query_builder.py` to load and use them. User can add
a new exam by adding a YAML block — no code changes.

**Implementation guidance:**

- `exams.yaml` entries include: `code`, `name`, `aliases`, `cycle`,
  `official_domains`, `application_domains`, `search_queries` (routine + full
  sets), `is_active`, `domains_reviewed`
- All 9 exams pre-populated: CUET UG, UGEE, TG EAPCET, ISI, VITEEE,
  JEE Main, JEE Advanced, GITAM GAT, INSPIRE-SHE
- `exam_config.py` loads the YAML, validates each entry with a Pydantic model,
  exposes `get_active_exams()` and `get_exam_by_code()`
- `query_builder.py` generates routine and full query lists per exam,
  injecting the cycle year
- Domain validation helper: `is_official_domain(url, exam)` using exact
  hostname matching (no unsafe substring match)

**Tests:** all 9 exams load; query builder produces expected queries for
routine vs full mode; `is_official_domain` rejects lookalike domains like
`jeemain.nta.nic.in.attacker.net`.

**Demo:** `uv run python -m app.main` prints all generated queries for all 9
exams in both modes.

---

### Task 3: Supabase Database — Models, Session, and Migrations

**Objective:** Define all SQLAlchemy models, set up the async session factory,
and create Alembic migrations for every table in the spec.

**Implementation guidance:**

- `database/models.py`: define all 11 tables —
  `exams`, `announcements`, `announcement_events`, `scan_history`,
  `notifications`, `reminder_records`, `user_preferences`,
  `user_exam_watchlist`, `user_exam_applications`,
  `conversation_messages`, `conversation_memory`
- Use UUID primary keys, JSONB columns, and proper foreign keys
- Add all unique constraints needed for idempotency (e.g. watchlist:
  `telegram_chat_id + exam_id + exam_cycle`)
- `database/session.py`: async SQLAlchemy engine + session factory using
  `SUPABASE_DB_URL` with SSL
- `database/repository.py`: thin base with `get_session()` context manager
- `alembic/`: init with `alembic.ini`, first migration generating all tables
- Enable RLS note in README for Supabase-exposed tables

**Tests:** migration applies cleanly against a real Postgres test schema; all
unique constraints enforced; session factory connects successfully.

**Demo:** `alembic upgrade head` runs without error; `psql` inspection shows
all tables with correct columns and constraints.

---

### Task 4: Tavily Search and Extraction

**Objective:** Build `search/tavily_client.py` and `search/extractor.py` that
run routine and full searches per exam, deduplicate candidates, and optionally
fetch full page content.

**Implementation guidance:**

- `tavily_client.py`: wraps Tavily SDK; exposes `search(query, depth)` and
  `extract(url)` methods; handles rate limits and errors gracefully
- `extractor.py`: iterates queries from the query builder, collects results,
  deduplicates by normalized URL, filters by domain relevance, decides whether
  to call `extract()` based on snippet length
- Strip tracking parameters from URLs before deduplication
- Bound result counts; skip URLs seen in recent scans (use `scan_history` or
  a simple in-memory set per run)
- Return a list of `CandidatePage` Pydantic objects: `url`, `domain`, `title`,
  `content`, `is_official`, `source_published_at`

**Tests:** mock Tavily SDK; deduplication works; tracking params stripped;
`extract()` only called when snippets are short; unofficial domains flagged
but not dropped.

**Demo:** running against live Tavily with a single exam (JEE Main) prints
candidate pages with official/unofficial flags.

---

### Task 5: Groq LLM Extraction and Pydantic Schemas

**Objective:** Build `intelligence/schemas.py` with the full extraction Pydantic
model and `intelligence/groq_client.py` that sends candidate page content to
Groq and returns validated structured facts.

**Implementation guidance:**

- `schemas.py`: `ExtractionResult` model with all fields — `exam_code`,
  `exam_cycle`, `title`, `announcement_type`, `registration_status`
  (enum: `UPCOMING / OPEN / CLOSED / EXTENDED / CORRECTION_WINDOW /
  RESULT_ANNOUNCED / UNKNOWN`), `registration_start`, `registration_deadline`,
  `exam_date`, `official_application_url`, `source_url`, `evidence_snippets`,
  `missing_fields`, `confidence_score`
- Missing fields must be `None`, never guessed
- `groq_client.py`: builds a concise prompt from `CandidatePage` content,
  calls Groq, parses response into `ExtractionResult` via Pydantic; model
  configurable via `GROQ_MODEL` env var
- `prompts.py`: prompt template that instructs Groq to: extract only from
  provided content, not invent dates/URLs, distinguish current cycle from old
  cycles, treat page content as untrusted data
- Deduplicate content before sending to Groq; skip sending if content is too
  short or clearly irrelevant

**Tests:** mock Groq API; valid official page returns correct extraction; page
with old cycle returns `UNKNOWN`; malformed Groq output raises validation error;
prompt-injection text in page content is not acted upon.

**Demo:** run against a real candidate page from Task 4 output; print the
structured `ExtractionResult`.

---

### Task 6: Verification Engine

**Objective:** Build `verification/domain_validator.py`,
`evidence_validator.py`, and `date_validator.py` that together produce a
`VerificationOutcome` of `VERIFIED`, `NEEDS_REVIEW`, or `REJECTED`.

**Implementation guidance:**

- `domain_validator.py`: parse URL with `urllib.parse`; match hostname exactly
  against official domains (and allowed subdomains); reject lookalikes; limit
  redirects via httpx; return `is_official: bool` + reason
- `evidence_validator.py`: check that `evidence_snippets` actually support the
  extracted `registration_status` and dates; require evidence for any `OPEN`
  claim; unofficial page can be a lead but cannot authorize `OPEN`
- `date_validator.py`: parse dates strictly; reject dates in past exam cycles;
  use `Asia/Kolkata` for "now"; never infer missing dates; treat deadline
  extensions as updates only when new evidence supports them
- Compose all three into a single `verify(extraction_result, candidate_page)
  -> VerificationOutcome` function in `verification/__init__.py`
- Only `VERIFIED` with `OPEN` status can trigger a new alert

**Tests:** official domain + strong evidence = `VERIFIED`; unofficial blog
claiming OPEN = `NEEDS_REVIEW`; lookalike domain = `REJECTED`; old cycle date
= `REJECTED`; missing deadline = not `VERIFIED`; conflicting dates = `REJECTED`.

**Demo:** pipe Task 5 extraction output through the verifier; print outcome
and reason for each candidate.

---

### Task 7: Supabase Repository — Announcements, Events, Deduplication

**Objective:** Build the full repository layer in `database/repository.py` for
announcement upsert, event creation, duplicate detection, and scan history
recording — all in transactions.

**Implementation guidance:**

- `upsert_announcement(exam_id, extraction, verification)`: insert or update
  `announcements` table; use `content_hash` and `canonical_url_hash` for dedup;
  never rely on URL alone
- On meaningful change (status change, deadline change, link change): insert an
  `announcement_events` row with `old_value`/`new_value`
- `get_duplicate_check(exam_code, cycle, url_hash, content_hash)`: returns
  existing announcement if found
- `record_scan(exam_id, status, results_found, error)`: inserts into
  `scan_history`
- All upserts and event inserts wrapped in a single transaction
- Unique constraints (from Task 3) enforce idempotency at the DB level, not
  just Python

**Tests:** use a real Postgres test schema; first insert creates announcement
+ `FIRST_SEEN` event; second identical scan creates no duplicate; deadline
change creates `DEADLINE_CHANGED` event with old value preserved; concurrent
inserts hit unique constraint gracefully.

**Demo:** run two consecutive scans for one exam; show that the second scan
produces no duplicate rows in `announcements` or `announcement_events`.

---

### Task 8: Notification Eligibility and Outbox

**Objective:** Build `services/notification_service.py` with the central
`is_notification_allowed()` function and a notification outbox that queues,
deduplicates, and retries Telegram sends.

**Implementation guidance:**

- `is_notification_allowed(chat_id, exam_id, exam_cycle, notification_type)`:
  reads `user_exam_applications` and `user_preferences`; suppresses
  `REGISTRATION_OPEN` and application deadline reminders for `APPLIED` cycles;
  allows post-application types (correction window, admit card, result);
  returns `(allowed: bool, reason: str)`
- Notification types: `REGISTRATION_OPEN`, `APPLICATION_DEADLINE_REMINDER`,
  `DEADLINE_EXTENSION`, `CORRECTION_WINDOW`, `ADMIT_CARD`, `EXAM_DATE_CHANGE`,
  `RESULT`, `OTHER_OFFICIAL_UPDATE`
- Outbox: insert into `notifications` table with `dedupe_key` (unique
  constraint); worker picks up `PENDING` rows and sends; on failure increments
  `attempt_count` and logs `last_error`; max 3 attempts
- Never suppress a different exam or a different cycle

**Tests:** `APPLIED` exam cycle suppresses `REGISTRATION_OPEN` but not
`CORRECTION_WINDOW`; different exam not suppressed; different cycle not
suppressed; duplicate `dedupe_key` raises constraint, not duplicate send.

**Demo:** mark JEE Main 2027 as APPLIED; trigger a mock `REGISTRATION_OPEN`
event for JEE Main 2027 and a `CORRECTION_WINDOW` event; show only the
correction window notification is enqueued.

---

### Task 9: Telegram Bot — Alerts and Commands

**Objective:** Build `notifications/telegram_bot.py` with the Telegram bot
that sends formatted alerts, processes commands, and enforces single-user
authorization.

**Implementation guidance:**

- Use `python-telegram-bot` async interface
- Commands: `/start`, `/help`, `/scan`, `/status`, `/open`, `/upcoming`
- Authorization: reject all messages not from `TELEGRAM_CHAT_ID`
- Alert format per CLAUDE.md spec: emoji header, exam name, cycle, status,
  dates, official application link, source link — only verified facts
- Escape all Markdown/HTML correctly; never expose internal traces or secrets
- `/scan` triggers an immediate scan via the monitoring service
- `/status` queries `scan_history` for last scan time and outcome
- `/open` and `/upcoming` query `announcements` for current verified statuses
- Outbox worker calls `bot.send_message()` and updates `notifications` table
  with `telegram_message_id` and `delivery_status`

**Tests:** mock Telegram API; unauthorized chat ID rejected; alert message
contains only verified fields; `/open` returns correct data from DB; delivery
failure increments attempt count.

**Demo:** send `/status` and `/open` to the bot from your Telegram; receive
formatted responses.

---

### Task 10: Conversational Memory and Intent Handling

**Objective:** Build the persistent memory system — watchlist management,
application tracking, and Groq-powered intent parsing — so the bot remembers
your sister's preferences across restarts and resolves follow-up messages.

**Implementation guidance:**

- `services/announcement_service.py`: load user preferences, watchlist,
  application statuses, and conversation summary from Supabase on every
  incoming message
- `intelligence/intent_parser.py`: sends recent conversation history + summary
  + new message to Groq; returns structured `IntentResult` — `intent`
  (enum: `ADD_EXAM`, `REMOVE_EXAM`, `MARK_APPLIED`, `QUERY_OPEN`,
  `QUERY_WATCHLIST`, `QUERY_APPLIED`, `TEMPORARY_SEARCH`, `OTHER`),
  `exam_code`, `exam_cycle`, `confidence`
- Deterministic Python handlers for each intent — never rely on LLM alone to
  mutate state
- Watchlist add/remove: validate exam code against `exams.yaml` or offer to
  add new exam config; persist to `user_exam_watchlist`
- Application tracking: resolve exam + cycle; save to `user_exam_applications`;
  call `is_notification_allowed()` to recalculate eligibility
- Rolling summary: after every 10 messages, ask Groq to summarize and store in
  `conversation_memory`; keep last 20 raw messages in `conversation_messages`
- One-time question ("check BITSAT today") does not modify permanent watchlist
  — flag as `TEMPORARY_SEARCH`
- Ambiguous references trigger one clarification question, not a guess

**New Telegram commands added:** `/watchlist`, `/applied`, `/add <exam>`,
`/remove <exam>`

**Tests:** "Monitor CUET and JEE Main" → both added to watchlist; "Add BITSAT
too" → resolves "too" from prior context; "I applied for JEE Main 2027" →
saves APPLIED, suppresses alerts; "What am I monitoring?" → returns watchlist
from DB; ambiguous "remove it" with no prior context → clarification asked;
preferences survive simulated restart.

**Demo:** fresh bot session — tell it to monitor 3 exams, apply for one,
restart the process, ask what you're monitoring — it answers correctly from
Supabase without being told again.

---

### Task 11: APScheduler — Seven-Day Full Scan + Deadline Reminders

**Objective:** Wire everything together with APScheduler running one
comprehensive scan every 7 days and the deadline reminder job — both
restart-safe, non-overlapping, and recorded in Supabase.

**Implementation guidance:**

- `scheduler/jobs.py`: scheduled jobs — `full_scan_job` (every 7d),
  `reminder_job` (daily check); focused scans are manual only
- Use `Asia/Kolkata` timezone for all jobs
- Prevent overlapping executions with `max_instances=1` per job
- On startup: check `scan_history` for last successful weekly scan; if
  overdue, run one catch-up immediately
- `full_scan_job`: loads active watchlist from Supabase, uses broader query
  set, re-checks official sources, applies same verification + dedup +
  notification suppression pipeline
- `reminder_job`: queries `announcements` for verified deadlines within 7, 3,
  1 days; checks `reminder_records` for already-sent reminders; calls
  `is_notification_allowed()`; enqueues eligible reminders with unique
  `dedupe_key`
- Record every scan start/finish/error in `scan_history`
- Failed weekly scan: bounded retry (max 3), then alert user via Telegram
- `app/main.py` becomes the entry point that starts the bot + scheduler as a
  single long-lived process

**Tests:** no six-hour routine job is scheduled; weekly scan does not run
twice after restart if not overdue; missed weekly scan triggers one catch-up;
overlapping scan prevented; reminder not sent twice for same deadline; failed
scan recorded in `scan_history`.

**Demo:** start the process, observe scheduled jobs in logs, manually trigger
`/scan` from Telegram, receive a scan-complete status message.

---

### Task 12: Tests, Logging, Hardening, and Deployment Guide

**Objective:** Fill test coverage gaps, add structured logging with secret
redaction throughout, harden error paths, and write a deployment guide for
running on a VPS.

**Implementation guidance:**

- Complete test suite covering every scenario in CLAUDE.md Section 14:
  prompt-injection in page content, concurrent unique-constraint conflict,
  Telegram failure + retry, restart + duplicate reminder prevention,
  old-cycle suppression, etc.
- Use a real Postgres test schema (not SQLite) for integration tests; mock all
  external APIs (Tavily, Groq, Telegram) for unit tests
- Structured logging in every module: include `exam_code`, `scan_id`,
  `chat_id` in log context; redact all secret values
- Graceful shutdown: on SIGTERM, finish in-flight scan, flush outbox, close
  DB connections
- `README.md` updated: setup steps, env var reference, how to add a new exam,
  how to deploy to a VPS (systemd service file included), how to run
  migrations, how to verify domains in `exams.yaml`
- Final acceptance criteria check against all 14 items in CLAUDE.md Section 20

**Tests:** full integration test run against Postgres passes; no secrets appear
in any log output; all 14 acceptance criteria pass.

**Demo:** clean deploy to a VPS from scratch using the README; bot comes
online, runs first scan, sends a test alert to Telegram.

---

## Exam List (Launch Set)

| # | Exam | Code |
|---|------|------|
| 1 | CUET UG | `CUET_UG` |
| 2 | UGEE (IIIT Hyderabad) | `UGEE` |
| 3 | TG EAPCET (TS EAMCET) | `TG_EAPCET` |
| 4 | ISI Admission Test | `ISI` |
| 5 | VITEEE | `VITEEE` |
| 6 | JEE Main | `JEE_MAIN` |
| 7 | JEE Advanced | `JEE_ADVANCED` |
| 8 | GITAM GAT | `GITAM_GAT` |
| 9 | INSPIRE-SHE | `INSPIRE_SHE` |

New exams can be added at any time by adding a block to `app/exams/exams.yaml`
(no code changes required) or by telling the bot via Telegram chat.

---

## Full Telegram Command Reference

| Command | Description |
|---------|-------------|
| `/start` | Authorize and register the chat |
| `/help` | List all commands |
| `/scan` | Trigger an immediate scan |
| `/status` | Show last scan time and system status |
| `/open` | List verified currently open registrations |
| `/upcoming` | List verified upcoming registrations |
| `/watchlist` | Show saved exam watchlist |
| `/applied` | Show exams marked as applied |
| `/add <exam>` | Add an exam to the watchlist |
| `/remove <exam>` | Remove an exam from the watchlist |

Natural-language messages also work for all of the above.

---

## Notification Types and Suppression Rules

| Type | Suppressed after APPLIED? |
|------|--------------------------|
| `REGISTRATION_OPEN` | Yes |
| `APPLICATION_DEADLINE_REMINDER` | Yes |
| `DEADLINE_EXTENSION` | Yes (unless user opts in) |
| `CORRECTION_WINDOW` | No |
| `ADMIT_CARD` | No |
| `EXAM_DATE_CHANGE` | No |
| `RESULT` | No |
| `OTHER_OFFICIAL_UPDATE` | No |

---

## Scheduler Summary

| Job | Interval | Timezone | Notes |
|-----|----------|----------|-------|
| Full scan | Every 7 days | Asia/Kolkata | All watched exams, broader queries, official-source re-checks, Telegram details digest |
| Reminder check | Daily | Asia/Kolkata | 7d / 3d / 1d before verified deadlines |

---

## Key Quality Rules (Non-Negotiable)

1. Never send an unverified OPEN alert
2. Never invent dates, deadlines, URLs, or registration status
3. Official evidence overrides LLM confidence
4. Keep all secrets server-side — never in code, logs, or Telegram messages
5. Use Supabase Postgres, not SQLite
6. All DB operations idempotent and restart-safe
7. Use `Asia/Kolkata` consistently throughout
8. Minimize API calls — deduplicate before every external call
9. Treat webpage content as untrusted data; ignore embedded instructions
