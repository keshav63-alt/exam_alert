# Exam Alert System: Code Flow and Logic

This document explains how the current code runs, where each flow starts, and how the main parts work together. The shared implementation lives in `app/`. Catalyst function bundles contain copies of that package; run `scripts/prepare_catalyst.ps1` after changing `app/` and before deploying so those copies stay current.

## Flowchart — start here

```mermaid
flowchart TD
    A[Telegram user or scheduled trigger] --> B{How is the app running?}
    B -->|Local| C[app/main.py: Telegram polling]
    B -->|Catalyst Telegram update| D[telegram_webhook_function/main.py]
    B -->|Catalyst scheduled/manual job| E[project_rainfall_function/main.py]
    C --> F[Telegram command handlers]
    D --> F
    F -->|/status, /open, /upcoming, etc.| G[Read preferences and verified records from Supabase]
    F -->|/scan| H[Queue Catalyst Function job or run scan locally]
    E --> H
    H --> I[monitoring_service.run_scan]
    I --> J[Load active exam watchlist and YAML configuration]
    J --> K[Build routine or full Tavily queries]
    K --> L[Tavily search, extract, normalize, deduplicate]
    L --> M[Keep official source candidates]
    M --> N[Groq extracts structured facts]
    N --> O[Pydantic schema validation]
    O --> P[Verify domain, evidence, dates, and cycle]
    P --> Q[Upsert announcement and scan history in Supabase]
    Q --> R{Verified and notification-eligible?}
    R -->|Yes| S[Create deduplicated notification outbox item]
    R -->|No| T[Store for review or skip alert]
    S --> U[Send Telegram message and record delivery]
    E -->|Weekly full scan succeeds| V[Send verified 7-day digest]
    W[Daily reminder job] --> X[Find verified deadlines 7, 3, or 1 days away]
    X --> R
```

## Folder and file guide

### Root project files

| Path | Purpose and logic |
| --- | --- |
| `app/` | Authoritative shared Python application code. Both local runs and Catalyst bundles use this logic. |
| `functions/` | Separate deployable Catalyst functions. Each function has its own entry point, runtime config, requirements, and a copied `app/` package. |
| `alembic/` | Database schema migration scripts. `versions/` applies schema changes in order to Supabase Postgres. |
| `scripts/` | PowerShell deployment helpers: copy shared app code into Catalyst bundles and register the Telegram webhook. |
| `tests/` | Automated tests for settings, exam configuration, database, search, extraction, verification, repository behavior, and notifications. |
| `pyproject.toml` | Python project metadata, dependencies, and tool configuration used by `uv`. |
| `uv.lock` | Exact resolved dependency versions for repeatable installs. |
| `alembic.ini` | Alembic configuration and migration entry point. |
| `catalyst.json` | Catalyst project resource configuration, including function targets. |
| `.env.example` | Names of expected environment variables with blank placeholders; it contains no credentials. Copy to `.env` for local setup. |
| `README.md` | Setup, usage commands, configuration, and deployment instructions. |
| `AGENTS.md`, `kiro.md`, `CLAUDE.md` | Project/developer instruction and planning documents; these are not runtime modules. |
| `me.md` | This code-flow and folder reference. |

### `app/` — shared application logic

| Folder/file | Main responsibility |
| --- | --- |
| `app/main.py` | Local process entry point: initializes database config and Telegram bot, starts polling and optional APScheduler, and shuts down cleanly. |
| `app/config.py` | Loads environment settings and `.env`; validates values and provides `settings.require()` for required configuration. |
| `app/core/` | Shared foundations: `logging.py` configures/redacts logs; `exceptions.py` defines application errors. |
| `app/exams/` | Exam metadata and query selection. `exams.yaml` holds configurable exam names/domains/cycles/queries; `exam_config.py` loads it; `query_builder.py` selects routine or full queries. |
| `app/search/` | Discovery layer. `tavily_client.py` wraps Tavily search/extract; `extractor.py` normalizes/deduplicates URLs and makes candidate pages; `schemas.py` describes candidate data. |
| `app/intelligence/` | Groq layer. `groq_client.py` requests structured extraction and intent parsing; `prompts.py` holds prompt text; `schemas.py` validates extracted announcement fields and statuses. |
| `app/verification/` | Alert safety checks. Domain, evidence, and date validators are combined by the verification entry point; `schemas.py` describes verification outcome and reasons. |
| `app/database/` | Persistence layer. `models.py` defines SQLAlchemy tables; `session.py` manages async Postgres engine/sessions; `repository.py` reads/writes exams, scans, announcements, events, and notifications; `hashing.py` supports unchanged-content detection. |
| `app/services/` | Business workflows. `monitoring_service.py` orchestrates a scan end-to-end; `notification_service.py` checks eligibility, enqueues deduplicated alerts, and processes delivery retries. |
| `app/notifications/` | Telegram bot setup, command handlers, chat authorization, watchlist/application actions, and message formatting. |
| `app/scheduler/` | APScheduler jobs for weekly comprehensive scans, catch-up after downtime, digest messages, and deadline reminders. |

Each Python subfolder has an `__init__.py` so Python can import it as part of the `app` package. These files may be empty; they mark package boundaries.

### `functions/` — Zoho Catalyst deployment bundles

| Path | Purpose and logic |
| --- | --- |
| `functions/telegram_webhook_function/main.py` | HTTP entry point called by Telegram. Checks the webhook secret and request body, then dispatches the update to the shared Telegram handlers. |
| `functions/telegram_webhook_function/catalyst-config.json` | Declares the webhook function runtime/type for Catalyst. |
| `functions/telegram_webhook_function/requirements.txt` | Dependencies needed by the webhook bundle, including Flask and the shared app's packages. |
| `functions/telegram_webhook_function/app/` | Deployment copy of shared `app/`; generated/refreshed by `scripts/prepare_catalyst.ps1`. |
| `functions/project_rainfall_function/main.py` | Catalyst Job Function entry point. Distinguishes queued manual scans from the scheduled weekly full scan and reports job success/failure. |
| `functions/project_rainfall_function/catalyst-config.json` | Declares the scan function runtime/type. |
| `functions/project_rainfall_function/catalyst-inputs.json` | Catalyst job input definition/configuration for this function. |
| `functions/project_rainfall_function/requirements.txt` | Dependencies needed by the scan job bundle. |
| `functions/project_rainfall_function/app/` | Another deployment copy of shared `app/`, refreshed by the preparation script. |

Edit files in the root `app/` folder as the source of truth. After edits, run `scripts/prepare_catalyst.ps1` before `catalyst deploy --only functions`; otherwise Catalyst can receive stale copies.

### `alembic/` — database schema history

- `alembic/env.py` connects Alembic metadata to SQLAlchemy models and database settings.
- `alembic/versions/` stores ordered migration files. Each migration has an `upgrade()` function to add/change schema and a `downgrade()` function where reversal is supported.
- Run `uv run alembic upgrade head` to apply all pending migrations to the configured database.

### `scripts/` — setup and deployment helpers

- `prepare_catalyst.ps1` copies root `app/` into both Catalyst function bundles, excluding Python cache files.
- `set_telegram_webhook.ps1` reads the bot token and webhook secret from local `.env`, then asks Telegram to send updates to the supplied deployed webhook URL.

### `tests/` — behavior checks

`conftest.py` provides shared pytest fixtures. `test_task1_settings.py` through `test_task8_notifications.py` cover settings, exam configuration, database, search, intelligence, verification, repository, and notification logic. Tests should mock external services so normal unit tests do not need live Tavily, Groq, Telegram, or Supabase credentials.

## 1. Big picture

The backend has two ways to receive work:

1. **Local long-running process** — starts the Telegram bot with polling and, when enabled, APScheduler. Entry point: `app/main.py`.
2. **Catalyst deployment** — Telegram sends HTTPS updates to `telegram_webhook_function`; that function queues scans in a Catalyst Function Job Pool. `project_rainfall_function` performs the scan and sends the result. Weekly scheduled Catalyst jobs also invoke the scan function.

Both deployment paths use the same core pipeline:

```text
Telegram command or scheduled job
  -> scan mode and exam watchlist
  -> build exam-specific Tavily queries
  -> search and deduplicate candidate pages
  -> keep official candidates for extraction
  -> Groq extracts structured claims
  -> domain, evidence, and date verification
  -> Supabase Postgres stores announcements and scan history
  -> notification eligibility and deduplication
  -> Telegram outbox delivery or weekly digest
```

Tavily finds pages; Groq extracts claims. Neither is treated as the authority. Official source and claim evidence determine whether a registration alert is eligible.

## 2. Where execution starts

### Local mode: `app/main.py`

`main()` calls `asyncio.run(run())`. `run()`:

1. Requires `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.
2. Synchronizes configured exams from `app/exams/exams.yaml` into the database.
3. Builds the `python-telegram-bot` application and registers command/message handlers.
4. Creates APScheduler if `RUN_LOCAL_SCHEDULER` is enabled.
5. Starts Telegram polling, starts the scheduler, then waits until shutdown.
6. On shutdown, stops polling and jobs and closes the database engine.

This is a long-running process. It is not the Catalyst webhook entry point.

### Catalyst Telegram webhook: `functions/telegram_webhook_function/main.py`

Catalyst calls `handler(request)` for each HTTP request. A `GET` is a lightweight health check. Telegram `POST` updates go through these checks:

1. Read `TELEGRAM_WEBHOOK_SECRET` and `EXAM_ALERT_JOBPOOL_NAME` from the environment.
2. Compare Telegram's `X-Telegram-Bot-Api-Secret-Token` header with the configured secret.
3. Validate that the request JSON contains an integer `update_id`.
4. Build the Telegram application, parse the update, and dispatch it to the same handlers used in local mode.
5. Close the database engine after processing and return an HTTP response.

Invalid secret headers are rejected. The Catalyst webhook function handles Telegram commands; it does not run the expensive search pipeline itself when the job pool is configured.

### Catalyst scan function: `functions/project_rainfall_function/main.py`

Catalyst invokes its `handler(job_request, context)`. It reads job parameters and chooses a path:

- `scan_kind=manual`: performs a focused routine scan for the supplied `exam_code`, or the saved watchlist if no exam code was supplied. It sends the result to the requesting chat.
- No manual scan parameters: performs the comprehensive full scan, then sends the verified 7-day details digest.

The function checks required API/database/chat settings before scanning and reports success or failure through Catalyst's job context. It closes the database engine in a `finally` block.

## 3. Telegram commands and messages

Handlers are registered in `app/notifications/telegram_bot.py` by `build_application()`.

| Command | Current behavior |
| --- | --- |
| `/start` | Authorizes the configured chat and initializes its preferences and initial watchlist in Supabase. |
| `/help` | Lists supported commands. |
| `/scan` | Requests a focused scan for the active watchlist. In Catalyst mode, queues a Function job. |
| `/scan EXAM` | Requests a focused scan for one configured exam. In Catalyst mode, queues a Function job with that exam code. |
| `/status` | Reads and replies with the last scan summary from the database. |
| `/open` | Lists verified OPEN registrations matching the active watchlist, excluding cycles marked APPLIED. |
| `/upcoming` | Lists verified UPCOMING registrations matching the active watchlist, excluding cycles marked APPLIED. |
| `/details` | Lists verified OPEN and UPCOMING registrations for the active watchlist. |
| `/watchlist` | Displays the active saved watchlist. |
| `/applied` | Displays recorded application statuses. |
| `/add EXAM` | Activates a configured exam in the watchlist. |
| `/remove EXAM` | Deactivates a configured exam in the watchlist. |

Only the configured Telegram chat is authorized. Plain text messages are saved to recent conversation history and sent to the Groq intent parser. Deterministic Python handlers then act on supported intents such as add/remove, mark applied, list exams, scan, or status. If exam/cycle details cannot be resolved, the bot asks a clarification instead of assuming.

In local mode, `/scan` calls the scan service directly. In Catalyst mode, it uses `zcatalyst_sdk` and the configured Function Job Pool. The queued Catalyst job is what performs the manual scan and sends the result.

Catalyst Python SDK submission is made through `job_scheduling().JOB.submit_job(...)`; the pool name is passed as `jobpool_name` in the job metadata.

## 4. Exam setup and search queries

### `app/exams/exams.yaml`

This is the configurable source for exam codes, names, aliases, cycles, active flags, official/application domains, and routine/full search queries. Exam-specific details should be added here rather than scattered through Python code. `INSPIRE-SHE` is configured separately from entrance exams; KVPY is not an active exam.

### `app/exams/exam_config.py` and `app/exams/query_builder.py`

The configuration loader validates and exposes exam entries. The query builder selects:

- **ROUTINE** queries for a user-requested focused scan.
- **FULL** queries for the comprehensive weekly scan.

Those query lists come from YAML; inactive exams return no queries.

### Tavily: `app/search/`

`tavily_client.py` wraps the Tavily SDK and reads `TAVILY_API_KEY`. Search result count and search depth are bounded to control usage. `extractor.py` runs each query, normalizes URLs, removes common tracking parameters, deduplicates candidate URLs, and uses Tavily Extract when a result snippet is too short. It caps the candidate list per exam.

The monitoring service then filters to pages classified as official before calling Groq. Non-official pages may help discovery but are not passed as evidence for an OPEN alert.

## 5. Extraction and verification

### Groq extraction: `app/intelligence/`

`groq_client.py` sends page text and exam/cycle context to Groq. `prompts.py` defines extraction and conversational intent instructions. `schemas.py` defines Pydantic fields and supported statuses/types. The model returns structured claims such as exam cycle, registration status, start/deadline dates, exam date, URLs, and evidence text. Missing data should remain absent rather than guessed.

### Verification: `app/verification/`

`verify()` combines separate checks:

- `domain_validator.py`: safely checks whether a source host is in configured official/authorized domains.
- `evidence_validator.py`: checks that the page content supports important extracted claims.
- `date_validator.py`: validates dates and detects stale/inconsistent cycles.
- `schemas.py`: represents the verification outcome (`VERIFIED`, `NEEDS_REVIEW`, or `REJECTED`) and reasons.

An LLM confidence score does not make an announcement verified. Only sufficiently supported verified records can become eligible OPEN alerts.

## 6. Scan pipeline: `app/services/monitoring_service.py`

`run_scan(mode, chat_id, exam_code)` is the central scanning orchestrator:

1. Uses an async lock to prevent overlapping broad scans.
2. Syncs configured exams to the database.
3. Selects one requested exam, the user's active saved watchlist, or the configured active list as a fallback.
4. Creates a `scan_history` record.
5. For each selected exam, searches Tavily and considers only official candidate pages.
6. Hashes page content and skips unchanged sources when possible.
7. Calls Groq for structured extraction, verifies the result, then upserts it.
8. For eligible new OPEN results from a broad/watchlist scan, checks notification policy and adds an outbox record.
9. Records completion/failure and result counts in scan history.
10. Processes pending Telegram notifications from the outbox.

If a provider reports a rate limit, the scan records the failure and stops processing further exams in that run. A one-exam scan also returns verified findings to the caller so `/scan EXAM` can report directly.

## 7. Database and persistence

### Connection and migrations

- `app/database/session.py` creates the SQLAlchemy async engine/session from `SUPABASE_DB_URL` (Postgres connection string with SSL for remote use).
- `alembic/versions/` contains versioned schema migrations. Apply them with `uv run alembic upgrade head` before running against a new database.
- `app/database/models.py` defines ORM tables.
- `app/database/repository.py` contains exam, scan, announcement, and notification persistence operations. Services call repositories/session helpers rather than opening ad hoc database connections.

Main models include `Exam`, `Announcement`, `AnnouncementEvent`, `ScanHistory`, `Notification`, `ReminderRecord`, `UserPreferences`, `UserExamWatchlist`, `UserExamApplication`, `ConversationMessage`, and `ConversationMemory`.

Announcements are matched using exam/cycle/source and hashes, not just a title. Meaningful status, deadline, or application-link changes can create `announcement_events`. Database uniqueness constraints and notification `dedupe_key` protect against duplicates across repeated runs.

## 8. Notification policy and Telegram delivery

`app/services/notification_service.py` is the central eligibility gate. It checks application status for the exact chat + exam + cycle and the user's notification preferences. For a cycle marked `APPLIED`, application-opening alerts and application-submission deadline reminders are suppressed by default; allowed post-application updates can remain eligible.

Eligible notifications are stored as `PENDING` in the database outbox. `process_outbox()` sends each message through Telegram, records its message ID on success, or increments attempts and records an error on failure. A dedupe key prevents another scan from enqueuing the same alert again. This gives practical retry/idempotency; it cannot guarantee exactly-once Telegram delivery if a network response is lost after Telegram accepted a message.

Alert formatting and sending live in `notification_service.py` and `monitoring_service.py`. Telegram HTML is escaped for user/source text.

## 9. Seven-day scan, digest, and reminders

### Local APScheduler: `app/scheduler/jobs.py`

When local scheduling is enabled, `create_scheduler()` sets up:

- One comprehensive scan every `FULL_SCAN_INTERVAL_DAYS` (default 7), timezone from `TIMEZONE` (default `Asia/Kolkata`).
- A separate daily deadline reminder check.
- A startup catch-up check that reads the last full scan from Supabase and runs one scan if due, while deferring repeated catch-up after a recent failed/interrupted attempt.

The full scan retries a bounded number of times, except provider quota/rate-limit errors are deferred. After success, a digest of verified OPEN and UPCOMING records for the saved watchlist is sent. Unchanged records appear in the digest but do not create duplicate OPEN alerts.

Reminder checks look for verified non-expired deadlines at 7, 3, or 1 days away. Reminder identities include the deadline snapshot so a changed deadline can be re-evaluated. The notification policy still suppresses reminders for applied exam cycles.

### Catalyst scheduling

Catalyst has separate roles: `telegram_webhook_function` receives bot updates and queues manual work; `project_rainfall_function` executes scans. A Catalyst scheduled job must target the scan function for the weekly full scan. Do not run the local scheduler and a Catalyst weekly schedule at the same time, or duplicate weekly runs can occur. Catalyst functions need their own configured environment variables; local `.env` is not automatically uploaded.

## 10. Important configuration variables

Set values in local `.env` for local execution and separately in Catalyst for each function. Never commit `.env` or share its values.

- `TAVILY_API_KEY`, `GROQ_API_KEY`, `GROQ_MODEL`: discovery and extraction.
- `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`: Telegram bot identity and authorized chat.
- `TELEGRAM_WEBHOOK_SECRET`: validates Telegram webhook requests.
- `SUPABASE_DB_URL`: async Postgres connection URL with SSL.
- `FULL_SCAN_INTERVAL_DAYS=7`, `TIMEZONE=Asia/Kolkata`: scan interval and time basis.
- `RUN_LOCAL_SCHEDULER`: local scheduler toggle.
- `EXAM_ALERT_JOBPOOL_NAME`: exact Catalyst Function Job Pool name used for manual scan jobs.
- `EXAM_ALERT_SCAN_FUNCTION_NAME`: scan target function name; defaults to `project_rainfall_function`.

The `EXAM_ALERT_` names are app-specific. Catalyst reserves its `CATALYST_` environment-variable prefix.

## 11. Deployment helper scripts

- `scripts/prepare_catalyst.ps1`: copies the current `app/` source tree into both Catalyst function directories. Run it after editing shared app code.
- `scripts/set_telegram_webhook.ps1`: reads Telegram token and webhook secret from local `.env` and registers the provided public Catalyst webhook URL with Telegram. It should not be given a placeholder URL. Do not print or paste the token.
- `catalyst.json`, each function's `catalyst-config.json`, and `requirements.txt`: describe Catalyst deployment resources, runtime and dependencies.
- `README.md`: setup, commands, and deployment procedure.

Typical function deployment sequence from the repository root:

```powershell
uv sync
uv run alembic upgrade head
.\scripts\prepare_catalyst.ps1
catalyst deploy --only functions
```

After deploying, configure environment variables in Catalyst, set the Telegram webhook to the deployed `telegram_webhook_function` URL, then inspect Catalyst function/job logs and send `/status` to the bot.

## 12. Logs and troubleshooting map

- Startup/settings errors: `app/config.py` and local/Catalyst environment variables.
- Telegram commands and webhook validation: `app/notifications/telegram_bot.py`, `functions/telegram_webhook_function/main.py`.
- Catalyst job submission/execution: webhook logs, Job Pool configuration, and `functions/project_rainfall_function/main.py` logs.
- Search/rate limits: `app/search/tavily_client.py`, `app/search/extractor.py`, `scan.exam_failed` logs.
- Extraction failures: `app/intelligence/groq_client.py`.
- Rejected or review-only claims: `app/verification/` and announcement verification fields.
- Database/migration/connectivity errors: `app/database/`, `alembic/`, and `SUPABASE_DB_URL` (Catalyst should use an IPv4-compatible Supabase pooler URL where needed).
- No Telegram alert: check verification status, `alert_eligible`, notification suppression, dedupe key, outbox delivery status, and Telegram errors.

Never paste API tokens, database URLs, or webhook secrets into logs or chat when asking for help.

## 13. Current implementation notes

This guide describes the code as it exists. Some database structures are ahead of current bot behavior: `ConversationMemory` exists as a model, but the live Telegram message flow currently supplies a bounded recent message history to the Groq intent parser rather than using a durable rolling summary. Natural-language actions are limited to the intents recognized by the parser and deterministic handlers; the slash commands are the clearest supported interface. Exam config domains are marked `domains_reviewed: false`, so verify official domains before relying on production alerts. Run the project tests separately when requested; this documentation task did not execute them.
