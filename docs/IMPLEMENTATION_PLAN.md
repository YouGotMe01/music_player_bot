# Implementation Plan: Telegram-Powered Personal Music Streaming Platform

## 1. Findings from Reference Repository (`YouGotMe01/AutoFilt-New-2023`)

An inspection of the reference repository revealed the following key architectural patterns and constraints:

1. **Licensing (`LICENSE`)**:
   - The reference repository is licensed under **GNU GPL v2.0** (and README references AGPL 2.0).
   - To avoid GPL/AGPL copyleft contamination, all code in this project is implemented **independently from scratch** using documented Pyrofork/MTProto, FastAPI, SQLAlchemy, and React patterns. No source code is copied from `AutoFilt-New-2023`.

2. **Pyrofork / Telegram Integration (`bot.py`, `plugins/index.py`, `plugins/channel.py`)**:
   - `Client` subclassing with `api_id`, `api_hash`, and session credentials (`session_string` or `bot_token`).
   - `iter_messages` pattern: batching `get_messages(chat_id, list(range(start_id, end_id + 1)))` in chunks of up to 200 message IDs to avoid FloodWait and memory bloat.
   - `message.empty` detects deleted/non-existent messages; `getattr(message, message.media.value, None)` extracts `audio`, `document`, or `voice` media attributes.
   - **Critical Telegram API Limitation (User Session vs. Bot Token)**:
     - Telegram Bot accounts cannot call `messages.getHistory` (`client.get_chat_history`) and cannot access arbitrary private channels unless added as an administrator. Even as admin, bots cannot list historical message IDs directly without knowing `last_msg_id` or probing IDs sequentially.
     - A **Telegram User Session (`TELEGRAM_SESSION_STRING`)** has full `get_chat_history` access to any private channel the user is a member of, enabling reliable initial scans, exact `last_indexed_message_id` incremental sync, and deleted-message verification.
     - **Design Decision**: Use `TELEGRAM_SESSION_STRING` (user session) as the primary indexing and download client, with optional `BOT_TOKEN` fallback mode (using bounded ID-range probing via `get_messages` when `TELEGRAM_SESSION_STRING` is not provided).

3. **File Reference Expiration (`database/ia_filterdb.py`)**:
   - Telegram `file_id` / `file_reference` tokens expire over time.
   - **Design Decision**: Store `(telegram_chat_id, telegram_message_id)` as the canonical lookup key alongside `telegram_file_id` and `telegram_file_unique_id`. Whenever downloading/streaming a file (or if a `FileReferenceExpired` error occurs), fetch the fresh `Message` via `get_messages(chat_id, message_id)`.

4. **Streaming & Range Requests (`web/stream_routes.py`, `web/utils/custom_dl.py`)**:
   - The reference repo uses `upload.GetFile` with cross-DC `media_sessions` for raw MTProto chunk streaming.
   - Per project constraints (1.5 GB RAM budget, 2 GB disk cache, single active listener, reliable HTML5 `<audio>` seeking), our primary streaming engine uses a **bounded LRU temporary disk cache** with **single-flight download locking** (preventing duplicate concurrent Telegram downloads), atomic `.part` writes, and chunked `aiofiles` HTTP `206 Partial Content` Range streaming.
   - Trade-offs of direct MTProto `upload.GetFile` streaming (DC migration, 4 KB/512 KB alignment, FloodWait on rapid scrubbing) are documented in `docs/ARCHITECTURE.md`.

---

## 2. Incremental Phases & Verification Plan

| Phase | Scope | Verification |
|---|---|---|
| **Phase 1** | Repo inspection, architecture design, project scaffolding | Plan & architecture docs reviewed |
| **Phase 2** | Config (`config.py`), SQLite + SQLAlchemy models + FTS5 (`database.py`, `models.py`), metadata & filename parser (`metadata.py`) | Unit tests for metadata, filename parsing, DB schema & FTS5 search |
| **Phase 3** | Pyrofork client wrapper (`telegram_client.py`) & channel indexer (`indexer.py`) with incremental sync, deduplication, deleted-message detection | Integration tests with mock Telegram provider (empty, non-audio, duplicates, deleted, interruption) |
| **Phase 4** | Security (`security.py`), login rate limiting, FastAPI REST API routers (`auth`, `library`, `songs`, `playlists`, `favorites`, `history`, `system`) | Auth, playlist, favorites, history, search, and unauthorized access tests |
| **Phase 5** | Bounded LRU disk cache (`cache.py`), single-flight downloader, HTTP Range streaming (`streaming.py`) | Cache eviction, concurrent request locking, 200/206/416 Range, and corrupt/disk-full tests |
| **Phase 6** | React + Vite frontend setup, theme CSS, Auth flow, Sidebar/MobileNav, Home, Search, Library pages | Vite production build passes without warnings/errors |
| **Phase 7** | Persistent single-instance HTML5 Audio `PlayerContext`, `PlayerBar`, `QueueDrawer`, shuffle/repeat logic | Frontend unit tests for queue/shuffle/repeat + manual/automated player verification |
| **Phase 8** | Playlists CRUD/reorder/duplicate, Favorites, Recently Played/History, Settings & Cache management pages | Full E2E UI verification |
| **Phase 9** | Comprehensive backend `pytest` suite + Playwright E2E UI test suite + bug fixes | All unit, integration, and Playwright UI tests pass |
| **Phase 10** | Multi-stage `Dockerfile`, `docker-compose.yml`, `Caddyfile`, `.env.example`, `.gitignore`, `.dockerignore`, `README.md`, operational runbook | Config validation, Docker build/compose lint, documentation completeness check |
