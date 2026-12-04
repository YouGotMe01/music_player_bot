# Architecture & Technical Reference

## 1. System Overview

WaveVault is a lightweight, single-user personal music streaming server designed to run comfortably within 1.5 GB RAM on a 4 vCPU / 8 GB RAM / 20 GB disk Linux VPS.

```
Browser (React + Vite + Single HTML5 <audio>)
   │  HTTP/HTTPS (HTTP-only signed cookie `tm_session`)
   ▼
Caddy Reverse Proxy
   │
   ▼
FastAPI + Uvicorn (Single async worker)
   ├── REST API (/api/library, /api/search, /api/playlists, /api/favorites, /api/history)
   ├── SQLite WAL + FTS5 (/app/data/music.db)
   ├── Bounded LRU Disk Cache (/app/data/cache, default 2 GB)
   └── Pyrofork MTProto Client (User Session or Bot fallback)
          │
          ▼
   Private Telegram Music Channels
```

## 2. Telegram Integration: User Session vs. Bot Token

Inspection of `YouGotMe01/AutoFilt-New-2023` highlights an important Telegram MTProto distinction:

- **User Session (`TELEGRAM_SESSION_STRING`) — Recommended**:
  - Can call `messages.getHistory` (`client.get_chat_history`) on any private channel the user belongs to, without requiring bot admin privileges.
  - Reliably discovers the latest message ID (`get_latest_message_id`) in a single RPC call, performs incremental indexing (`last_msg_id + 1 .. latest_id`), and verifies deleted messages (`message.empty`).
- **Bot Token (`BOT_TOKEN`) — Optional Fallback**:
  - Telegram prevents bots from calling `get_chat_history` and restricts bots to channels where they are explicitly added as administrators.
  - In bot-only mode, `PyroforkTelegramClient.get_latest_message_id` uses an exponential + binary search probe with batched `get_messages` calls (up to 200 IDs per batch).

### File Reference Expiration
Telegram `file_id` values embed a temporary `file_reference` token that expires periodically. The `songs` table therefore treats `(telegram_chat_id, telegram_message_id)` as the canonical pointer and always fetches a fresh `Message` via `get_messages(chat_id, message_id)` before downloading audio or thumbnails, retrying cleanly on `FileReferenceExpired` and `FloodWait`.

## 3. Streaming Engine & Direct MTProto Streaming Trade-offs

### Implemented Architecture (Bounded LRU Disk Cache + HTTP Range)
1. `GET /api/songs/{id}/stream` authenticates the HTTP-only session cookie.
2. `AudioCacheManager.ensure_cached(song)` checks `/app/data/cache/{song_id}.{ext}`.
3. On cache miss, a **single-flight `asyncio.Task` lock** ensures multiple concurrent requests (e.g., browser initial request + Range probes) trigger **at most one** Telegram download.
4. Downloads write to `.{song_id}.{uuid}.part` and atomically rename via `os.replace`, preventing corrupt partial entries on connection drops.
5. `AudioCacheManager.evict_if_needed` enforces `CACHE_MAX_SIZE_GB` (default `2.0` GB) via LRU (`st_atime`/`st_mtime`), skipping files actively pinned by open stream readers.
6. `build_audio_stream_response` serves `200 OK`, `206 Partial Content`, or `416 Range Not Satisfiable` in 64 KB async chunks via `aiofiles`, keeping memory footprint minimal.

### Alternative: Direct Telegram-to-Browser MTProto Chunk Streaming
Direct MTProto streaming (as seen in `AutoFilt-New-2023`'s `web/utils/custom_dl.py` using `raw.functions.upload.GetFile` with cross-DC `Session` / `ExportAuthorization`) avoids disk writes completely, **but carries practical limitations for HTML5 audio seeking**:
- `upload.GetFile` requires offsets aligned to `4096` bytes and chunk limits that are powers of 2 up to `512 KB` / `1 MB`.
- Rapid browser scrubbing generates many small `Range` requests across different offsets, risking Telegram `FloodWait` rate limits and multi-DC handshake latency spikes.
- Loss of connection mid-stream requires re-negotiating DC media sessions.

Because a 2 GB LRU disk cache fits easily inside the 20 GB VPS disk budget while providing instant zero-latency seeking and single-download efficiency, the bounded LRU cache is the primary streaming backend.

## 4. Database & Search

- **SQLite WAL mode** (`PRAGMA journal_mode=WAL`, `PRAGMA foreign_keys=ON`) allows concurrent reads during indexing writes.
- **SQLite FTS5** (`songs_fts`) with `AFTER INSERT / UPDATE / DELETE` triggers keeps full-text indexes synchronized across `title`, `artist`, `album`, and `filename`, supplemented by case-insensitive multi-word `LIKE` fallback for mid-word substring matches.
