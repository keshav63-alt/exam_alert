# Exam Alert System

A personal Python service that searches for exam and admission announcements, checks the source and evidence, saves findings in Supabase Postgres, and sends eligible alerts to one authorized Telegram chat.

This is a backend service. Keep it running on a computer or server that stays online; scheduled jobs do not run while the process is stopped.

## Contents

- [What it does](#what-it-does)
- [Requirements](#requirements)
- [First-time setup on Windows](#first-time-setup-on-windows)
- [Configure `.env`](#configure-env)
- [Database setup](#database-setup)
- [Start and stop the service](#start-and-stop-the-service)
- [Use it in Telegram](#use-it-in-telegram)
- [Automatic scans and alerts](#automatic-scans-and-alerts)
- [Exam configuration](#exam-configuration)
- [Project folders and important files](#project-folders-and-important-files)
- [Logs and troubleshooting](#logs-and-troubleshooting)
- [Tests](#tests)
- [Security and current limitations](#security-and-current-limitations)

## What it does

The scan pipeline is:

1. Load the active exams and the user's saved watchlist.
2. Build exam-specific search queries and search with Tavily.
3. Prefer official-domain pages and extract page text when a search snippet is too short.
4. Ask Groq to extract structured announcement facts.
5. Validate dates, domains, and evidence in Python. The LLM's confidence alone does not authorize an alert.
6. Save announcements, scan history, event history, and notification records in Supabase Postgres.
7. Queue and send eligible Telegram notifications while suppressing duplicates and ineligible application prompts.

Weakly supported or unofficial pages can be retained for review, but they must not trigger a verified open-registration alert.

## Requirements

- Windows, macOS, or Linux
- Python 3.11 or newer
- [`uv`](https://docs.astral.sh/uv/) for dependency and command management
- A Supabase Postgres database
- API credentials for Tavily and Groq
- A Telegram bot token and your Telegram chat ID

## First-time setup on Windows

Open PowerShell in the project folder:

```powershell
cd C:\Users\kesha\OneDrive\Desktop\codexsss\exam_aleart
```

Install `uv` if needed, then install the project dependencies:

```powershell
uv sync
```

Create your local environment file:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and fill in the required credentials described below. Do not paste credentials into chat or commit `.env` to Git.

## Configure `.env`

The application reads settings from `.env` in the project root. `.env.example` documents every supported variable.

| Variable | Purpose |
| --- | --- |
| `TAVILY_API_KEY` | Search and extract web pages. |
| `GROQ_API_KEY` | Extract structured announcement facts and parse conversational intents. |
| `GROQ_MODEL` | Groq model name; a default is provided in `.env.example`. |
| `TELEGRAM_BOT_TOKEN` | Token from Telegram's `@BotFather`. |
| `TELEGRAM_CHAT_ID` | The only Telegram chat allowed to use the bot and receive alerts. |
| `SUPABASE_URL` | Supabase project URL (currently informational; direct Postgres access is configured below). |
| `SUPABASE_DB_URL` | Server-side Postgres connection URL used by SQLAlchemy and Alembic. |
| `FULL_SCAN_INTERVAL_DAYS` | Automatic comprehensive scan and details digest interval; default is `7` days. Must be at least 1. |
| `MAX_GROQ_PAGES_PER_EXAM` | Maximum official pages sent to Groq per exam in one scan; default is `3`. |
| `EXAM_CYCLE` | Default exam cycle when the YAML exam entry does not set one. |
| `TIMEZONE` | Scheduler and date comparison timezone; default is `Asia/Kolkata`. |
| `LOG_LEVEL` | Logging verbosity: `DEBUG`, `INFO`, `WARNING`, or `ERROR`. |

Use a server-side Postgres connection URL with SSL. The documented form is:

```text
postgresql+asyncpg://USER:PASSWORD@HOST:5432/postgres?ssl=require
```

Use the Supabase direct database connection for Alembic migrations as documented in `.env.example`. Do not use a dashboard login as a database credential. Keep the URL private; it contains a password.

To obtain Telegram details, create the bot with `@BotFather`, then obtain your numeric chat ID (for example, from `@userinfobot`). Configure that one chat ID in `.env`; messages from other chats are ignored.

## Database setup

After filling in `SUPABASE_DB_URL`, apply all versioned migrations:

```powershell
uv run alembic upgrade head
```

Run this command again after pulling code that adds a migration, before starting the updated application. Migrations create and update the schema; they do not configure your API keys.

## Start and stop the service

Start the long-running Telegram bot and scheduler:

```powershell
uv run python -m app.main
```

Keep this terminal open. The process must stay online for automatic scans and Telegram polling. Stop it with `Ctrl+C`; the application attempts a graceful shutdown.

On first contact, send `/start` to your bot from the configured Telegram account. It initializes your user preferences and adds active configured exams to the initial watchlist. After changing configuration or code, stop and restart the process for the changes to take effect.

## Use it in Telegram

Commands are restricted to `TELEGRAM_CHAT_ID`.

| Command | What it does |
| --- | --- |
| `/start` | Initializes your saved preferences and initial active-exam watchlist. |
| `/help` | Shows the supported commands. |
| `/details` | Lists verified open and upcoming announcements in your saved active watchlist, including cycle, status, available dates, and source/application links. |
| `/open` | Lists verified open registrations in your watchlist. |
| `/upcoming` | Lists verified upcoming registrations in your watchlist. |
| `/scan` | Runs a scan now for your saved watchlist. It returns a short scan summary; eligible new alerts are sent separately. |
| `/scan JEE Main` | Checks just the named configured exam and returns verified findings for that scan. Replace `JEE Main` with another configured exam name. |
| `/status` | Shows the latest scan summary. |
| `/watchlist` | Lists exams currently enabled for your account. |
| `/add CUET UG` | Adds a configured exam to your watchlist. |
| `/remove UGEE` | Disables a configured exam on your watchlist. |
| `/applied` | Lists application statuses recorded for your account. |

`/details`, `/open`, and `/upcoming` show data already saved in the database; use `/scan` to request a fresh search. A result is only shown as an open alert when it passes the verification and eligibility checks. Available dates may be omitted when an official source does not provide them.

## Automatic scans and alerts

- **Automatic comprehensive scan:** one scan of every exam in the saved watchlist every `FULL_SCAN_INTERVAL_DAYS` (default 7 days), using broader queries. After a successful scan, Telegram receives the verified details digest.
- **Deadline reminder job:** checks daily for eligible verified deadlines 7, 3, and 1 day away.
- **Manual scan:** `/scan` or `/scan <exam>` in Telegram. Manual scans use focused queries and can be run at any time.

Every scan is recorded in `scan_history`. Search and LLM calls are bounded to control usage; unchanged official page content can be skipped. Duplicate alerts are prevented using stored notification records and unique database keys. The service does not promise exactly-once delivery if Telegram or the network fails.

After each successful comprehensive scan, the bot sends a **7-day verified exam details** digest to Telegram. It lists verified open and upcoming registrations for every exam in the saved active watchlist, including cycle, status, available start/deadline/exam dates, and official application/source links. Entries for exam cycles marked `APPLIED` are omitted from this application-focused digest. If no eligible verified entries are found, the bot sends a short message saying so. A failed or rate-limited full scan does not send a success digest.

The terminal shows application logs (scan start/end, failures, and warnings). Telegram receives the full verified details digest after each successful automatic seven-day scan, and separate alerts only for eligible new or changed information. Use `/details` to request the saved verified list at any time.

The scheduler runs only while the application is running. It has a startup catch-up check for the comprehensive scan; it cannot scan while the computer is off.

## Exam configuration

Edit `app/exams/exams.yaml` to change the exam catalog, aliases, cycles, search queries, active state, and official/application domains. The initial catalog includes JEE Main, JEE Advanced, CUET UG, VITEEE, UGEE, TG EAPCET, ISI Admission Test, GITAM GAT, and INSPIRE-SHE.

Before trusting alerts for an exam, verify its actual official and authorized application hostnames and set `domains_reviewed: true`. The current YAML entries are marked `false` as best-effort drafts. The domain validator intentionally avoids unsafe substring matching. INSPIRE-SHE is a scholarship programme and is not a B.Tech entrance examination.

To add an exam, add a YAML entry with a unique code, display name, aliases, cycle, domains, and routine/full search queries. Then restart the application. The exam database rows are synchronized from this configuration at startup and before scans.

## Project folders and important files

```text
app/                         Application source code
  config.py                  Reads and validates settings from .env
  main.py                    Starts Telegram polling, scheduler, and shutdown handling
  core/                      Shared logging, secret redaction, and exceptions
  exams/                     Exam catalog, configuration loading, and query building
  search/                    Tavily search, extraction, and candidate-page schemas
  intelligence/              Groq prompts, extraction schemas, and LLM client
  verification/               Domain, evidence, date, and overall verification rules
  database/                   SQLAlchemy models, sessions, repositories, and hashes
  services/                   Scan orchestration and notification/outbox behavior
  notifications/              Telegram commands and bot setup
  scheduler/                  Routine/full scan and deadline reminder jobs
alembic/                      Database migration environment and migration history
  versions/                   Version-controlled schema changes
tests/                        Automated tests and shared fixtures
```

Important root files:

| File | Purpose |
| --- | --- |
| `README.md` | This usage, setup, and code map. |
| `AGENTS.md` | Project requirements and implementation/quality constraints for coding agents. |
| `kiro.md` | Project planning/task notes. |
| `CLAUDE.md` | Legacy project requirements reference. `AGENTS.md` contains the current scheduling requirement. |
| `pyproject.toml` | Python package metadata, dependencies, and pytest settings. |
| `uv.lock` | Exact dependency resolution used by `uv sync`. |
| `.env.example` | Safe template listing configuration variables; copy to `.env`. |
| `.env` | Your private local secrets and settings; never commit or share it. |
| `.gitignore` | Excludes `.env`, virtual environments, caches, and generated files from Git. |
| `alembic.ini` | Alembic migration configuration. |

Key source files:

| File | Purpose |
| --- | --- |
| `app/exams/exams.yaml` | Data-driven list of exams, cycles, domains, aliases, and search phrases. |
| `app/exams/exam_config.py` | Loads and validates the YAML configuration and resolves exam names. |
| `app/exams/query_builder.py` | Selects routine or full queries for each exam. |
| `app/search/tavily_client.py` | Tavily SDK wrapper for search and page extraction. |
| `app/search/extractor.py` | Runs queries, normalizes/deduplicates candidate URLs, and identifies official pages. |
| `app/intelligence/groq_client.py` | Calls Groq for structured extraction and conversational intent parsing. |
| `app/intelligence/prompts.py` | LLM instructions; retrieved page content is treated as untrusted input. |
| `app/intelligence/schemas.py` | Pydantic models for extracted announcement facts. |
| `app/verification/domain_validator.py` | Checks official and authorized hostnames. |
| `app/verification/evidence_validator.py` | Checks whether source text supports important extracted claims. |
| `app/verification/date_validator.py` | Validates dates and cycle freshness. |
| `app/verification/__init__.py` | Combines verification checks and returns the verification outcome. |
| `app/database/models.py` | SQLAlchemy table definitions. |
| `app/database/session.py` | Async Postgres engine and transaction-scoped sessions. |
| `app/database/repository.py` | Database reads/writes, announcement upserts, scan history, and notification persistence. |
| `app/database/hashing.py` | Stable source/content hashes used for change detection. |
| `app/services/monitoring_service.py` | Coordinates search, extraction, verification, storage, and alert enqueueing. |
| `app/services/notification_service.py` | Applies notification eligibility, duplicate suppression, and outbox delivery. |
| `app/notifications/telegram_bot.py` | Telegram command handlers and authorized-chat checks. |
| `app/scheduler/jobs.py` | APScheduler jobs for routine/full scans, catch-up, and reminders. |
| `app/core/logging.py` | Logging setup and registered-secret redaction. |
| `app/core/exceptions.py` | Shared application exception types. |
| `alembic/env.py` | Connects Alembic to the configured database and SQLAlchemy metadata. |
| `alembic/versions/*.py` | Ordered database schema migrations. Apply with `uv run alembic upgrade head`. |
| `tests/conftest.py` | Shared pytest setup and fixtures. |
| `tests/test_task*.py` | Unit tests organized by implementation area. |

## Logs and troubleshooting

- **Missing configuration error:** check `.env` names and values, then restart. Never include secret values in a support message.
- **Database connection or migration error:** verify the Supabase Postgres URL, SSL option, network access, and that migrations completed.
- **Telegram bot does not respond:** verify the bot token and numeric chat ID, send `/start` from that same chat, and keep the process running.
- **No alert appears:** check the terminal logs and `/status`; alerts are sent only for newly eligible verified information. Use `/details` to inspect already stored open/upcoming results.
- **Tavily or Groq rate limit:** wait for the provider quota window to reset. Requests are intentionally bounded, and a rate-limited scan can stop before processing every exam.
- **Need one result for troubleshooting:** use `/scan <exam>` rather than `/scan` to check one exam.

## Tests

Install the development dependencies with `uv sync`, then run the existing suite with:

```powershell
uv run pytest
```

Tests that need live Supabase access are marked `integration`; ordinary unit tests should use mocks and should not require live API credentials. Use a separate test database for integration checks.

## Security and current limitations

- Keep `.env`, API keys, bot tokens, and database credentials private. `.gitignore` excludes `.env`.
- The Postgres URL is a backend credential. Do not place it in a browser, frontend, screenshot, or public repository.
- Domain allowlists in the supplied exam YAML are currently marked `domains_reviewed: false`; review them before relying on alerts.
- The bot serves only the configured Telegram chat ID. It is a personal-use service, not a multi-user hosted service.
- The scheduler cannot work while the process or host is offline. Use an always-on host for continuous monitoring.
- Conversation memory and natural-language handling exist in the codebase, but review the project acceptance criteria and tests before treating every conversational feature as production-ready.
- No automated test run is claimed by this README update.
