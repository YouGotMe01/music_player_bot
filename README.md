# WaveVault — Telegram-Powered Personal Music Streaming Platform

A lightweight, self-hosted, dark-themed personal music streaming web application backed by private Telegram channels.

## Features

- **Telegram Private Channel Backend**: Index one or more private Telegram channels via Pyrofork MTProto (`TELEGRAM_SESSION_STRING` user session recommended, optional `BOT_TOKEN` fallback).
- **Incremental Indexing & Deletion Tracking**: Tracks `last_msg_id` per channel so startups never rescan the entire channel; detects duplicates (`telegram_file_unique_id`), skips non-audio files, and marks deleted Telegram messages unavailable.
- **Metadata Extraction Priority**: Embedded tags (`mutagen` ID3/FLAC/MP4) -> Filename parsing -> Telegram audio metadata. Extracts embedded cover art and Telegram thumbnails.
- **Bounded LRU Streaming Engine**: Single-flight downloads into a configurable temporary disk cache (default `2 GB`) with HTTP `206 Partial Content` Range seeking and zero duplicate concurrent downloads.
- **Full-Text Search**: Local SQLite FTS5 + partial substring matching across title, artist, album, and filename.
- **Modern Web Player**: React + Vite + Vanilla CSS with persistent single-instance HTML5 `<audio>`, playlists (CRUD, reorder, duplicate), favorites, listening history, shuffle, repeat (`off` / `all` / `one`), and queue management.
- **Security**: Single-user scrypt password auth, signed HTTP-only session cookies, login rate limiting, and protected streaming endpoints.

---

## Quick Start (Docker Compose — Recommended for VPS)

### 1. Obtain Telegram API Credentials

1. Visit <https://my.telegram.org/apps> and log in with your Telegram phone number.
2. Create an application (choose any short name and platform) to obtain your **`API_ID`** and **`API_HASH`**.
3. Create one or more **private Telegram channels** and upload your audio files there.
4. Find each channel's numeric ID (e.g., `-1001234567890`). You can forward a message from the channel to `@userinfobot` or inspect it with Pyrofork.

> **User Session vs. Bot Token:**
> Telegram Bot accounts cannot call `get_chat_history` and cannot access private channels unless added as an administrator. Using a **user session (`TELEGRAM_SESSION_STRING`)** is strongly recommended for full incremental indexing and deletion checks across any private channel your account belongs to.

### 2. Configure Environment

```bash
cp .env.example .env
```

Generate your secret key, password hash, and Telegram user session string (using Python 3.12 locally or inside a temporary container):

```bash
# 1. Generate APP_SECRET_KEY
python3 -c "import secrets; print(secrets.token_hex(32))"

# 2. Generate APP_PASSWORD_HASH
python3 backend/scripts/hash_password.py

# 3. Generate TELEGRAM_SESSION_STRING (interactive Telegram login)
pip install pyrofork
python3 backend/scripts/generate_session.py
```

Fill in `.env`:
- `API_ID`, `API_HASH`, `TELEGRAM_SESSION_STRING`
- `TELEGRAM_CHANNEL_IDS` (e.g. `-1001234567890` or `-100111 -100222`)
- `APP_SECRET_KEY`, `APP_USERNAME`, `APP_PASSWORD_HASH`
- `WEB_APP_URL` (optional public `https://` URL of your server; enables the bot's `/open` command and Mini App menu button)
- Set `COOKIE_SECURE=true` and update `Caddyfile` with your domain name if exposing over HTTPS.

### 3. Start the Application

```bash
mkdir -p data/cache/artwork data/cache/session
sudo chown -R 10001:10001 data
docker compose up -d --build
```

Open `http://<your-server-ip>` (or `https://your-domain.com`) and sign in with `APP_USERNAME` and your password.

---

## Local Development

### Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Vite dev server runs on `http://localhost:5173` and proxies `/api/*` to `http://127.0.0.1:8000`.

---

## Operations & Maintenance

### Updating the Application

```bash
git pull
docker compose up -d --build
```

### Mobile VPS Control & Deploy (GitHub Actions + InstaBox)

To start, rebuild, check status, or pause/stop your InstaBox VPS directly from the GitHub mobile app (avoiding hitting the 8-hour continuous run cooldown):

1. Generate an API key (`ibk_...`) at <https://dashboard.instabox.sh/api-keys>.
2. In your GitHub repository **Settings → Secrets and variables → Actions**:
   - Add **Secret**: `INSTABOX_API_KEY` = `ibk_...`
   - Add **Variable**: `INSTABOX_BOX` = your InstaBox box name or ID (e.g. `shiny-breeze-6972`)
   - *(Optional Variable)*: `VPS_APP_DIR` = path to the repo on the VPS (defaults to `~/music_player_bot`)
3. In `.env` on the VPS, set `KEEPALIVE_INTERVAL_MINUTES=0` (and leave `ENABLE_KEEPALIVE_CRON` unset) so the box auto-pauses after 30 min idle if you forget to turn it off, instead of burning 8 hours nonstop.
4. From GitHub **Actions → VPS Control & Deploy → Run workflow**, choose:
   - `start`: Wake/resume the VPS and ensure Docker containers are running.
   - `deploy`: Wake/resume, `git pull`, rebuild containers (`docker compose up -d --build`), and verify `/api/health`.
   - `suspend`: Pause the VPS immediately when done listening (keeps memory/containers, resumes fast, zero cooldown).
   - `stop`: Power off the VPS cleanly (keeps `/data` disks, zero cooldown).
   - `status`: Check state and timers without waking a paused box.

### Viewing Logs

```bash
docker compose logs -f app
docker compose logs -f caddy
```

### Backing Up & Restoring SQLite Database

Use SQLite's online `.backup` command so WAL transactions are flushed cleanly:

```bash
# Backup
sqlite3 ./data/music.db ".backup './music-backup-$(date +%F).db'"

# Restore (stop app first)
docker compose stop app
cp ./music-backup-YYYY-MM-DD.db ./data/music.db
docker compose start app
```

### Cleaning the Temporary Audio Cache

- **Via UI**: Go to **Settings -> Clean Cache**.
- **Via CLI**:
  ```bash
  curl -X DELETE http://localhost:8000/api/system/cache -b cookies.txt
  ```

---

## Running Tests

### Backend Unit & Integration Tests (`pytest`)

```bash
cd backend
pytest -v
```

### Frontend Unit Tests

```bash
cd frontend
npm run test:unit
```

### End-to-End Browser UI Tests (Playwright)

```bash
cd frontend
npm run build
npx playwright install chromium
npx playwright test
```

---

## License & Attribution

Implemented independently from scratch. Architectural patterns for Pyrofork MTProto `get_messages` batching and Telegram file ID handling were informed by studying `YouGotMe01/AutoFilt-New-2023` (GPL-2.0) without reusing its source code.
