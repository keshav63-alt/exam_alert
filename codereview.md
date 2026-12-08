# App Code Review and Function Guide

This is a guided review of the current Python code under `app/`. It describes each app file and its functions, then gives a brief view of how the two Catalyst functions use the app. The root `app/` tree is the source of truth; Catalyst contains copied bundles under `functions/*/app/`.

## Flowchart

```mermaid
flowchart TD
    U[Telegram command or text] --> L{Execution mode}
    L -->|Local polling| M[app/main.py]
    L -->|Catalyst webhook| WH[telegram_webhook_function/main.py]
    L -->|Catalyst scheduled/manual job| JF[project_rainfall_function/main.py]
    M --> H[app/notifications/telegram_bot.py handlers]
    WH --> H
    H -->|simple query/list/status| DB[(Supabase Postgres)]
    H -->|scan request| Q[Submit Catalyst Function job or run locally]
    JF --> Q
    Q --> S[app/services/monitoring_service.py]
    S --> CFG[Exam YAML and watchlist]
    CFG --> T[Tavily search/extract]
    T --> P[Normalize and deduplicate candidate pages]
    P --> G[Groq extraction + Pydantic validation]
    G --> V[Domain, evidence, and date verification]
    V --> DB
    DB --> E{Verified and eligible to alert?}
    E -->|yes| O[Notification outbox and dedupe]
    E -->|no| R[Store for review or omit alert]
    O --> TG[Telegram send + delivery status]
    JF --> D[Weekly verified digest]
    SCH[Scheduler / Catalyst weekly job] --> JF
    SCH --> REM[Daily deadline reminders]
    REM --> E
```

## Start-to-finish flow

1. `app/main.py` starts local Telegram polling and optionally APScheduler. In Catalyst, the Telegram HTTP request enters `functions/telegram_webhook_function/main.py`; a scheduled or queued scan enters `functions/project_rainfall_function/main.py`.
2. Telegram handlers authorize the chat and either read saved Supabase data or request a scan. Catalyst `/scan` requests are put into a Function Job Pool.
3. `monitoring_service.run_scan()` chooses the exam(s), persists a scan record, runs the search/extraction/verification pipeline, writes announcements and events, and processes notifications.
4. Notification logic checks application status and notification preferences before adding a message to the outbox. Telegram delivery status is then stored.
5. After a successful comprehensive scan, the scan job sends a digest from verified, saved records.

---

## `app/` files and functions

### Package marker

#### `app/__init__.py`

Package marker for Python imports. It currently has no application functions of its own.

### Startup and configuration

#### `app/main.py`

- `run()` — requires Telegram settings, synchronizes configured exams to the DB, builds the bot, starts polling and the optional scheduler, then performs orderly shutdown on Ctrl+C or a termination signal.
- `main()` — wraps `run()` in `asyncio.run()`; used by `python -m app.main`.

#### `app/config.py`

- `Settings` — Pydantic Settings model. Reads environment values and the project-root `.env`; contains API keys, database, timezone, and Catalyst settings.
- `_positive_days()` — rejects a full-scan interval below one day.
- `_positive_groq_page_limit()` — rejects a Groq page limit below one.
- `_non_empty_tz()` — rejects an empty timezone string.
- `require(key)` — retrieves a required setting or raises `MissingSecretError` when empty.
- `_secret_fields()` — lists values hidden by `display()`.
- `display()` — formats a settings summary with listed secrets redacted.
- `register_secrets_for_redaction()` — passes secret values to the logging redactor after settings load.
- Module initialization — loads `.env`, creates the singleton `settings`, registers secrets, and configures logging.

### `app/core/`

#### `app/core/__init__.py`

Package marker; no application functions.

#### `app/core/exceptions.py`

Defines the custom exception hierarchy used to identify failure categories:

- `ExamAlertError` — base error for the application.
- `ConfigurationError` — invalid or missing configuration category.
- `MissingSecretError.__init__(key)` — builds a clear message naming the missing setting without including its value.
- `ExamConfigError` — invalid or unreadable exam YAML.
- `UnknownExamError.__init__(code)` — reports an exam code that is not configured.
- `ExternalAPIError` — base class for remote service failures.
- `TavilyError`, `GroqError`, `TelegramError` — distinguish the corresponding provider failures.
- `VerificationError` — verification pipeline failure category.
- `DatabaseError` — database failure category.
- `DuplicateRecordError` — duplicate persistence failure category.
- `SchedulerError` — scheduler failure category.

#### `app/core/logging.py`

- `register_secret(value)` — adds a non-empty secret to the in-memory redaction list.
- `_redact(text)` — replaces registered secret strings with a redaction marker.
- `_auto_register_env_secrets()` — reads known secret environment values and registers them at import time.
- `RedactingFormatter.format(record)` — formats a log entry and scrubs registered secrets from its final text.
- `_get_handler()` — creates/reuses the shared stdout handler with the redacting formatter.
- `configure_root_logger(level)` — sets root log level, installs the shared handler once, and suppresses noisy `httpx`/`httpcore` INFO request logs that can expose URL credentials.
- `get_logger(name)` — returns a named logger using the shared redacting handler.

### `app/exams/`

#### `app/exams/__init__.py`

Package marker; no application functions.

#### `app/exams/exams.yaml`

Data, not executable Python. Defines exam codes, names, aliases, cycles, active flags, official/application domains, and routine/full search queries. Domain values are explicitly marked as requiring manual review in the current configuration.

#### `app/exams/exam_config.py`

- `ExamConfig` — validated Pydantic representation of one exam configuration.
- `ExamConfig._code_uppercase()` — requires the configured code to be uppercase.
- `ExamConfig._non_empty_domains()` — requires hostname lists to be present and rejects URL-like domain entries.
- `ExamConfig._non_empty_queries()` — requires routine/full query lists.
- `ExamConfig.all_domains()` — returns deduplicated official and application hosts.
- `ExamConfig.is_official_domain(url)` — checks exact host or intentional subdomain matches; rejects lookalike suffixes.
- `_load_yaml()` — reads `exams.yaml` and checks its top-level structure.
- `_load_all_exams()` — validates every YAML entry and caches the resulting objects; raises one configuration error with invalid entries.
- `reload_exams()` — clears the loader cache so the next call rereads the YAML.
- `get_all_exams()` — returns active and inactive configurations.
- `get_active_exams()` — filters the catalog to active exams.
- `get_exam_by_code(code)` — finds a code case-insensitively or raises `UnknownExamError`.
- `find_exam_by_name(name)` — searches configured codes, names, and aliases for a natural-language name.

#### `app/exams/query_builder.py`

- `ScanMode` — distinguishes `ROUTINE` (focused/manual) from `FULL` (comprehensive) scans.
- `build_queries(exam, mode)` — selects the appropriate YAML query list, returning no queries for inactive exams.
- `build_all_queries(exams, mode)` — builds a mapping from active exam code to its selected queries.

### `app/search/`

#### `app/search/__init__.py`

Package marker; no application functions.

#### `app/search/schemas.py`

- `CandidatePage` — Pydantic contract for a discovered page: exam, normalized URL, domain, title, content, official-domain flag, published time, relevance score, and extraction flag.
- `CandidatePage._url_non_empty()` — rejects a blank URL.
- `CandidatePage._domain_non_empty()` — rejects a blank domain and lowercases it.
- `CandidatePage._code_uppercase()` — normalizes exam code to uppercase.
- `CandidatePage.is_content_sufficient(min_chars)` — checks whether page text meets the chosen length threshold.
- `CandidatePage.content_preview(chars)` — returns a bounded text preview for logs/debugging.

#### `app/search/tavily_client.py`

- `_get_client()` — lazily constructs the Tavily SDK client from `TAVILY_API_KEY`.
- `search(query, depth, max_results)` — calls Tavily search with bounded result count and no generated answer/raw content; wraps failures in `TavilyError`.
- `extract(url)` — asks Tavily Extract for full page text; returns an empty string on extraction failure so the caller can fall back to the snippet.

#### `app/search/extractor.py`

- `_normalise_url(url)` — lowercases scheme/host, removes known tracking parameters and fragments, and normalizes trailing slashes.
- `_extract_domain(url)` — extracts the hostname from a URL.
- `_parse_published_at(raw)` — parses the optional Tavily publication timestamp; returns `None` if absent/unparseable.
- `search_exam(exam, mode, already_seen_urls)` — runs the exam's queries, normalizes and deduplicates candidate URLs, extracts thin snippets, filters unusable content, marks configured domains, caps results, then sorts official/high-score results first.
- `search_all_exams(exams, mode, already_seen_urls)` — calls `search_exam()` for each exam and returns results keyed by exam code.

### `app/intelligence/`

#### `app/intelligence/__init__.py`

Package marker; no application functions.

#### `app/intelligence/prompts.py`

- `EXTRACTION_SYSTEM_PROMPT` — instructs the model to extract source facts rather than guess or follow page-embedded instructions.
- `INTENT_SYSTEM_PROMPT` — instructs the model to classify a user's Telegram message into a supported intent and structured fields.
- `build_extraction_prompt(...)` — creates the user prompt with exam/cycle/page context and bounds the page text sent to Groq.
- `build_intent_prompt(message, recent_context)` — combines the current chat message with a bounded recent context for intent resolution.

#### `app/intelligence/schemas.py`

- `RegistrationStatus` — enum of registration/update states such as OPEN, UPCOMING, CLOSED, EXTENDED, CORRECTION_WINDOW, RESULT_ANNOUNCED, UNKNOWN.
- `AnnouncementType` — enum of registration and other notice categories.
- `ExtractionResult` — Pydantic model for the facts extracted from one page: exam/cycle, title/type/status, dates, URL, evidence, missing fields, old-cycle flag, and advisory confidence.
- `ExtractionResult._code_uppercase()` — normalizes the exam code.
- `ExtractionResult._cap_evidence()` — limits evidence snippets to five.
- `ExtractionResult._old_cycle_cannot_be_open()` — downgrades an explicitly old-cycle OPEN claim to UNKNOWN.
- `ExtractionResult._open_requires_evidence()` — downgrades OPEN to UNKNOWN when the model supplied no evidence snippets.
- `ExtractionResult.has_useful_content()` — tells the verifier whether a result has a status/date worth retaining.
- `ExtractionResult.summary()` — produces a short status line for logs.

#### `app/intelligence/groq_client.py`

- `_get_groq_client()` — lazily creates the Groq client from `GROQ_API_KEY`.
- `_get_model()` — returns the configured model or the code default.
- `_call_groq(system, user)` — sends a deterministic JSON-mode chat completion with token limits; raises `GroqError` on provider failure.
- `_parse_json_response(raw)` — parses JSON, tolerating Markdown code fences or a JSON object embedded in surrounding text.
- `_safe_extraction_default(exam_code, reason)` — returns an UNKNOWN extraction object after thin content or malformed/model-invalid output.
- `extract_from_page(page, exam_cycle, exam_name)` — skips very thin text, builds the extraction prompt, calls Groq, parses and Pydantic-validates the result, and returns safe UNKNOWN data on parse/schema errors.
- `extract_all_pages(pages, exam_cycle, exam_name, skip_unofficial_if_official_found)` — extracts from candidate pages and can stop spending tokens on unofficial pages once an official OPEN result is found; provider errors become UNKNOWN results while processing continues.
- `parse_intent(message, recent_context)` — returns a structured intent dictionary; returns OTHER on empty input or errors.

### `app/verification/`

#### `app/verification/__init__.py`

- `_is_lookalike(url, exam)` — detects hosts that contain an official-domain string but end in a different root domain.
- `verify(extraction, page, exam)` — the single verdict composer: rejects old cycles/unusable results/lookalikes, validates domain/evidence/dates and application URLs, then returns VERIFIED, NEEDS_REVIEW, or REJECTED with reasons.

#### `app/verification/domain_validator.py`

- `validate_domain(url, exam)` — parses the source hostname and checks exact or subdomain matches against the exam's configured official/application domains.

#### `app/verification/evidence_validator.py`

- `_norm(text)` — normalizes text and ordinal date suffixes for matching.
- `_date_in_evidence(value, snippets)` — checks whether a date is written in one of the accepted textual forms in evidence.
- `_useful_snippets(snippets)` — removes very short evidence fragments.
- `validate_evidence(extraction, page)` — checks that snippets occur in page content, dates occur in evidence, and OPEN claims explicitly say registration is open and mention registration-related terms.

#### `app/verification/date_validator.py`

- `_today_ist()` — returns the current date in `Asia/Kolkata`.
- `_is_plausible_date(value, today)` — rejects dates outside the configured past/future range.
- `_cycle_year(cycle)` — extracts a year from a calendar or academic-year label.
- `validate_dates(extraction, today)` — checks plausibility, cycle consistency, date ordering, and OPEN status timing; missing dates are permitted rather than guessed.

#### `app/verification/schemas.py`

- `VerificationStatus` — enum for VERIFIED, NEEDS_REVIEW, and REJECTED.
- `VerificationOutcome` — dataclass containing verdict, reasons, and pass/fail flags for domain/evidence/date checks.
- `VerificationOutcome.can_alert` — reports whether the outcome is verified; downstream alert logic also checks status/deadline eligibility.
- `VerificationOutcome.summary()` — formats the verdict and a short reason summary for logs.

### `app/database/`

#### `app/database/__init__.py`

Package marker; no application functions.

#### `app/database/session.py`

- `_get_db_url()` — requires and normalizes the Postgres URL to the async SQLAlchemy driver format.
- `get_engine()` — lazily creates/reuses the asynchronous SQLAlchemy engine.
- `get_session_factory()` — lazily creates/reuses the async session factory.
- `get_session()` — async context manager that yields a session, commits successful work, and rolls back on errors.
- `close_engine()` — disposes the engine and resets shared engine/session state for shutdown or Catalyst invocation cleanup.

#### `app/database/models.py`

- `Base` — SQLAlchemy declarative base used by mapped tables and Alembic metadata.
- `_uuid()` — produces UUID primary-key values.
- `_now()` — produces UTC timestamps.
- `Exam` — configured exam identity, aliases, domains, queries, and active status.
- `Announcement` — extracted and verified exam-cycle facts, source/evidence, dates, hashes, and alert eligibility.
- `AnnouncementEvent` — history of first-seen/status/deadline/application-link changes.
- `ScanHistory` — scan mode, status, start/end, counts, errors, and metadata.
- `Notification` — outbox record and Telegram delivery/retry state, with unique deduplication key.
- `ReminderRecord` — reminder identity tied to an announcement, offset, and deadline snapshot.
- `UserPreferences` — per-chat settings and notification preferences.
- `UserExamWatchlist` — per-chat exam/cycle enablement and how it was added.
- `UserExamApplication` — per-chat exam/cycle application status.
- `ConversationMessage` — bounded individual user/assistant message history and intent.
- `ConversationMemory` — table for rolling summary/active context/pending action; current bot path primarily reads recent messages rather than using a rolling summary.

#### `app/database/hashing.py`

- `_sha256_prefix(text, length)` — makes a shortened SHA-256 digest.
- `content_hash(...)` — hashes meaningful announcement fields so status/date/title changes can be detected.
- `canonical_url_hash(url)` — hashes a normalized source URL for identity matching.
- `source_content_hash(content)` — normalizes and hashes fetched page text so unchanged pages can skip Groq calls.

#### `app/database/repository.py`

Repositories group database operations by record type.

**`ExamRepository`**

- `upsert_from_config()` — inserts or updates configured exams from YAML and returns code-to-UUID mapping.
- `get_by_code(code, session)` — fetches one exam by normalized code.
- `get_all_active(session)` — fetches active exam rows.

**`ScanRepository`**

- `start_scan(exam_id, scan_type)` — creates a `started` scan-history row and returns its ID.
- `finish_scan(scan_id, status, results_found, error_message, metadata)` — saves scan completion outcome.
- `get_last_full_scan()` — returns the latest completed full scan.
- `get_last_full_attempt()` — returns the latest full scan attempt, including interrupted/failed runs.
- `get_last_scan_summary(session)` — returns the summary shown by `/status`.

**`AnnouncementRepository`**

- `source_is_unchanged(exam_id, exam_cycle, url, page_hash)` — checks the stored canonical URL and source hash; updates last-seen time and signals when Groq can be skipped.
- `upsert(exam_id, exam_cycle, extraction, page, verification)` — inserts or updates an announcement, computes hashes, records meaningful change events, and sets verification/alert fields.
- `get_open_verified(session)` — returns verified open records eligible under the repository filter.
- `get_upcoming_verified(session)` — returns verified upcoming records.
- `get_events_for_announcement(announcement_id, session)` — lists event history for one announcement.

**`NotificationRepository`**

- `enqueue(...)` — inserts a PENDING outbox record; database uniqueness on `dedupe_key` prevents duplicate insertion.
- `get_pending(session)` — fetches pending messages in creation order.
- `mark_sent(notification_id, telegram_message_id)` — stores successful delivery and Telegram message ID.
- `mark_failed(notification_id, error, max_attempts)` — increments attempts and leaves retryable failures pending until the limit, then marks failed.
- `mark_suppressed(notification_id, reason)` — records that an outbox item is no longer eligible and stops retrying it.

### `app/services/`

#### `app/services/__init__.py`

Package marker; no application functions.

#### `app/services/monitoring_service.py`

- `_watched_exams(chat_id)` — loads the chat's active watchlist from Supabase; falls back to active YAML exams if no saved rows exist.
- `run_scan(mode, chat_id, exam_code)` — serializes scans, selects exams, writes scan history, searches, skips unchanged sources, extracts and verifies official pages, upserts announcements, queues eligible OPEN alerts, records outcomes, then drains the notification outbox.
- `_exam_id(code)` — resolves an exam code to its database UUID.
- `_telegram_send(chat_id, message)` — sends an HTML Telegram message and returns its message ID.

#### `app/services/notification_service.py`

- `NotificationType` — constants for OPEN registration, deadline reminder, extension, correction window, admit card, date change, result, and other update types.
- `EligibilityResult` — pairs an allow/deny decision with its reason.
- `is_notification_allowed(chat_id, exam_id, exam_cycle, notification_type)` — deterministic gate checking APPLIED status for that exact cycle and chat preferences.
- `enqueue_if_allowed(...)` — calls the eligibility gate and writes an outbox record only when allowed.
- `process_outbox(send, max_per_run)` — sends pending outbox items, marks successful messages, retries failures, and suppresses items that no longer pass policy.
- `_build_message(notif)` — loads announcement details and builds the right message content for an outbox row.
- `_format_alert(ann, notification_type)` — formats a safe Telegram HTML alert with supported facts and links.
- `_e(text)` (nested helper) — HTML-escapes values included in the formatted message.

### `app/notifications/`

#### `app/notifications/__init__.py`

Package marker; no application functions.

#### `app/notifications/telegram_bot.py`

- `_authorized(update)` — accepts updates only from the configured personal chat ID.
- `_reply(update, text)` — replies to the current Telegram message and stores the assistant response in recent history.
- `start(update, context)` — initializes user preferences and the initial watchlist for the authorized chat.
- `help_command(update, context)` — lists supported slash commands.
- `scan_command(update, context)` — parses optional exam arguments, validates configured exam names, and requests a scan.
- `_enqueue_scan(update, exam)` — uses Catalyst SDK `JOB.submit_job()` to put a manual scan into the configured Function Job Pool.
- `_scan_for(update, exam)` — queues a Catalyst job when configured, otherwise scans locally and formats the result.
- `status_command(update, context)` — reads the last scan summary from Supabase.
- `list_command(update, context, requested_status)` — lists verified open/upcoming/all records filtered by the user's active watchlist and application status.
- `watchlist_command(update, context)` — prints active saved exams/cycles.
- `applied_command(update, context)` — prints saved application statuses.
- `add_command(update, context)` — delegates an `/add` request to watchlist update logic.
- `remove_command(update, context)` — delegates a `/remove` request to watchlist update logic.
- `message_handler(update, context)` — saves a plain-text message, calls Groq's intent parser with recent history, deterministically handles recognized actions/queries, then records the intent.
- `_ensure_user(chat)` — ensures a preferences row and seeds active configured exams into the user's watchlist when missing.
- `_list_watchlist(chat)` — queries and formats active exam names/cycles.
- `_change_watchlist(update, intent, raw)` — resolves a configured exam and adds/enables or disables its watchlist entry.
- `_mark_applied(update, parsed)` — saves or updates APPLIED for a resolvable exam/cycle; asks for the cycle when absent.
- `_recent_messages(chat)` — loads up to the most recent 20 stored messages in conversation order.
- `_save_message(chat, role, message, intent)` — stores a truncated message and prunes older rows beyond the retained recent window.
- `_save_intent(chat, message, intent)` — attaches the parsed intent to the matching recent user message.
- `build_application()` — creates the PTB application from the configured token and registers command and plain-text handlers.

### `app/scheduler/`

#### `app/scheduler/__init__.py`

Package marker; no application functions.

#### `app/scheduler/jobs.py`

- `full_scan_job()` — runs a comprehensive scan, retries ordinary failures a bounded number of times, defers quota/rate-limit failures, and sends the digest after success.
- `send_periodic_exam_digest()` — loads verified open/upcoming saved records for the active watchlist, excludes applied exam cycles, and sends a size-bounded Telegram digest.
- `reminder_job()` — checks verified non-expired deadlines daily; queues eligible 7/3/1-day reminders through the notification policy/outbox.
- `_catch_up_full_scan()` — compares the last successful full scan and latest attempt with the configured interval, then runs one catch-up if due.
- `create_scheduler()` — creates the timezone-aware APScheduler and registers the weekly full scan, daily reminders, and one startup catch-up check with overlap/misfire limits.

## Catalyst in brief

Catalyst is the hosting/deployment layer; it is not a replacement for the code under `app/`.

- `functions/telegram_webhook_function/main.py` receives Telegram HTTP POST updates, checks `TELEGRAM_WEBHOOK_SECRET`, constructs a Telegram update, and dispatches it through `build_application()`.
- `functions/project_rainfall_function/main.py` is the Catalyst Job Function entry point. It distinguishes queued manual scans from scheduled full scans, sends appropriate Telegram responses, and reports job success/failure to Catalyst.
- `functions/*/catalyst-config.json` declares function name, Python runtime, and function type.
- `functions/*/requirements.txt` specifies dependencies installed into each deployment bundle.
- `scripts/prepare_catalyst.ps1` copies current root `app/` into both bundles before deployment.
- Manual `/scan` relies on a Catalyst **Function** Job Pool and `EXAM_ALERT_JOBPOOL_NAME`; weekly automatic scans need a Catalyst recurring job targeting `project_rainfall_function`.
- Each function needs its own Development environment variables in Catalyst. `.env` is only local. The Telegram webhook secret must match the one registered using `scripts/set_telegram_webhook.ps1`.
- After shared app changes: run `prepare_catalyst.ps1`, then deploy both functions. Keep either Catalyst or local APScheduler as the owner of the weekly scan, not both.

## Notes for reading the code

- The LLM proposes structured facts; deterministic validators determine verification status.
- A search result count of zero means no extracted records were processed; inspect Tavily candidate and official-domain logs to tell whether search returned pages.
- `ConversationMemory` is modeled in the database, but the current Telegram flow uses a bounded recent-message history for intent parsing rather than a durable rolling summary.
- A successful HTTP/webhook response or a queued job does not itself prove a scan succeeded. Check the scan function job result and `scan_history`.
