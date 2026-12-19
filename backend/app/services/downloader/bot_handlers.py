"""Pyrofork bot command and inline keyboard handlers (WZML-X style UX)."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass, field
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple
import uuid

from app.config import Settings
from app.services.downloader.cookies import (
    MAX_COOKIES_FILE_BYTES,
    clear_uploaded_cookies,
    get_cookies_status,
    save_cookies_file,
)
from app.services.downloader.download_manager import DownloadManager
from app.services.downloader.masstamilan import (
    MassAlbum,
    MassSearchResult,
    MasstamilanBlockedError,
    is_masstamilan_url,
)
from app.services.downloader.spotify_downloader import is_spotify_url
from app.services.downloader.web_downloader import (
    WebAlbum,
    WebSearchResult,
    extract_masstamilan_query,
    is_youtube_url,
)
from app.services.telegram_client import TelegramProvider

logger = logging.getLogger(__name__)

_QUALITY_VALUES = {"auto", "flac", "mp3", "320", "128", "zip"}


@dataclass
class _CachedInteraction:
    kind: str  # "query" | "search" | "album"
    payload: Any
    user_id: int
    quality: str = "auto"
    force: bool = False
    created_at: float = field(default_factory=time.monotonic)


class _InteractionStore:
    """Short-lived token store keeping Telegram callback_data strictly under 64 bytes."""

    def __init__(self, ttl_seconds: int = 1800, max_items: int = 200) -> None:
        self._ttl = ttl_seconds
        self._max = max_items
        self._items: Dict[str, _CachedInteraction] = {}

    def put(self, entry: _CachedInteraction) -> str:
        self._prune()
        token = uuid.uuid4().hex[:8]
        self._items[token] = entry
        return token

    def get(self, token: str) -> Optional[_CachedInteraction]:
        self._prune()
        return self._items.get(token)

    def _prune(self) -> None:
        now = time.monotonic()
        expired = [k for k, v in self._items.items() if now - v.created_at > self._ttl]
        for k in expired:
            self._items.pop(k, None)
        while len(self._items) > self._max:
            oldest = next(iter(self._items))
            self._items.pop(oldest, None)


def parse_command_args(raw_text: Optional[str]) -> Tuple[str, str, bool]:
    """Parse `/cmd [flags] <url_or_query>` into (query_or_url, quality, force)."""
    if not raw_text:
        return "", "auto", False

    parts = raw_text.strip().split()
    if parts and parts[0].startswith("/"):
        parts = parts[1:]

    quality = "auto"
    force = False
    remaining: List[str] = []

    i = 0
    while i < len(parts):
        tok = parts[i]
        low = tok.lower()
        if low in ("-f", "--force"):
            force = True
            i += 1
            continue
        if low in ("-zip", "--zip"):
            quality = "zip"
            i += 1
            continue
        if low in ("-q", "--quality") and i + 1 < len(parts):
            cand = parts[i + 1].lower()
            if cand in _QUALITY_VALUES:
                quality = cand
            i += 2
            continue
        if low.startswith("-q=") or low.startswith("--quality="):
            cand = low.split("=", 1)[1]
            if cand in _QUALITY_VALUES:
                quality = cand
            i += 1
            continue
        remaining.append(tok)
        i += 1

    return " ".join(remaining).strip(), quality, force


def _is_authorized(settings: Settings, user_id: Optional[int]) -> bool:
    if user_id is None:
        return False
    allowed = settings.parsed_allowed_user_ids
    return bool(allowed and user_id in allowed)


def _is_private_chat(msg) -> bool:
    chat = getattr(msg, "chat", None)
    chat_type = getattr(chat, "type", None)
    if chat_type is None:
        return False
    return str(chat_type).lower().endswith("private")


def _build_album_quality_reply(
    album: MassAlbum,
    token: str,
) -> tuple[str, object]:
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    details = [f"🎵 **{album.title}**"]
    if album.year:
        details.append(f"📅 **Year:** {album.year}")
    if album.music_director:
        details.append(f"🎼 **Music:** {album.music_director}")
    if album.starring:
        details.append(f"🎭 **Cast:** {album.starring}")
    details.append(f"🎧 **Tracks found:** {len(album.tracks)}")
    details.append("\nSelect download mode & quality (original tags & artwork preserved):")

    buttons = []
    if album.tracks:
        buttons.append(
            [
                InlineKeyboardButton("320kbps Tracks", callback_data=f"mass:q:{token}:320"),
                InlineKeyboardButton("128kbps Tracks", callback_data=f"mass:q:{token}:128"),
            ]
        )
    zip_row = []
    if album.zip_320_url:
        zip_row.append(InlineKeyboardButton("📦 320kbps ZIP", callback_data=f"mass:q:{token}:zip"))
    if album.zip_128_url:
        zip_row.append(InlineKeyboardButton("📦 128kbps ZIP", callback_data=f"mass:q:{token}:zip128"))
    if zip_row:
        buttons.append(zip_row)
    buttons.append([InlineKeyboardButton("❌ Close", callback_data="src:close")])

    return "\n".join(details), InlineKeyboardMarkup(buttons)


def _build_web_quality_reply(
    title: str,
    artist: str,
    year: Optional[str],
    track_count: Optional[int],
    token: str,
) -> tuple[str, object]:
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    details = [f"🌐 **{title}** [YouTube Music]"]
    if artist:
        details.append(f"🎤 **Artist:** {artist}")
    if year:
        details.append(f"📅 **Year:** {year}")
    if track_count:
        details.append(f"🎧 **Tracks:** {track_count}")
    details.append("\nSelect download format (metadata & cover art embedded):")

    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("FLAC (Best)", callback_data=f"web:q:{token}:flac"),
                InlineKeyboardButton("320kbps MP3", callback_data=f"web:q:{token}:320"),
                InlineKeyboardButton("128kbps MP3", callback_data=f"web:q:{token}:128"),
            ],
            [InlineKeyboardButton("❌ Close", callback_data="src:close")],
        ]
    )
    return "\n".join(details), markup


def register_downloader_handlers(
    telegram: TelegramProvider,
    manager: DownloadManager,
    settings: Settings,
) -> None:
    """Attach WZML-X style downloader commands, callbacks, and notifier to the bot client."""
    store = _InteractionStore()

    async def _notify_chat(chat_id: int, text: str) -> None:
        bot = telegram.get_bot_client()
        if bot is None:
            return
        await bot.send_message(chat_id=chat_id, text=text, disable_web_page_preview=True)

    manager.set_notifier(_notify_chat)

    def _attach(client) -> None:
        from pyrogram import filters
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        async def _guard(msg) -> Optional[int]:
            uid = getattr(getattr(msg, "from_user", None), "id", None)
            if not _is_authorized(settings, uid):
                await msg.reply_text(
                    "⛔ Unauthorized. Add your Telegram user ID to `ADMIN_USER_ID` or `BOT_ALLOWED_USER_IDS`."
                )
                return None
            return uid

        async def _show_live_status(target_msg, *, edit: bool = False) -> None:
            from pyrogram.errors import MessageNotModified

            text = manager.format_status_board()
            markup = manager.build_status_markup()
            if edit:
                try:
                    sent = await target_msg.edit_text(
                        text, reply_markup=markup, disable_web_page_preview=True
                    )
                    status_msg = sent if sent is not None else target_msg
                except MessageNotModified:
                    status_msg = target_msg
            else:
                status_msg = await target_msg.reply_text(
                    text, reply_markup=markup, disable_web_page_preview=True
                )
            if manager.list_active_tasks():
                manager.register_status_message(status_msg.chat.id, status_msg.id, text)

        @client.on_message(filters.command(["help"]))
        async def _on_help(_c, msg):
            if await _guard(msg) is None:
                return
            await msg.reply_text(
                "🎧 **Isaimini Music Downloader Bot (WZML-X Style)**\n\n"
                "**Commands:**\n"
                "• `/dl <url_or_query>` — Auto-detect Spotify/YouTube/Masstamilan or pick source\n"
                "• `/spotify <url_or_query>` — Download Spotify track/album/playlist via spotDL\n"
                "• `/mass <url_or_query>` — Search Tamil/Web albums (Masstamilan + YouTube Music fallback)\n"
                "• `/ytm <url_or_query>` — Search or download directly from YouTube Music\n"
                "• `/search <query>` — Search albums & songs interactively\n"
                "• `/status` — Live auto-updating progress board\n"
                "• `/cancel [gid]` — Cancel an active task (or reply to status)\n"
                "• `/cancelall` — Cancel all queued/running tasks\n"
                "• `/queue` — View recent and active download jobs\n"
                "• `/cookies` — Upload or check `cookies.txt` for yt-dlp/spotDL (DM only)\n"
                "• `/clearcookies` — Remove uploaded `cookies.txt` (DM only)\n"
                "• `/open` — Open Isaimini Web Player\n\n"
                "**Optional Flags:**\n"
                "• `-q flac` | `-q 320` | `-q 128` | `-q zip` (quality/mode)\n"
                "• `-f` / `--force` (skip duplicate check and re-upload)",
                disable_web_page_preview=True,
            )

        @client.on_message(filters.command(["cookies"]))
        async def _on_cookies(c, msg):
            if await _guard(msg) is None:
                return
            if not _is_private_chat(msg):
                await msg.reply_text(
                    "🔒 Please use `/cookies` in a **private chat** with the bot so your cookies are not exposed."
                )
                return

            doc_msg = msg if getattr(msg, "document", None) else getattr(msg, "reply_to_message", None)
            doc = getattr(doc_msg, "document", None) if doc_msg is not None else None
            if doc is not None:
                file_size = getattr(doc, "file_size", 0) or 0
                if file_size > MAX_COOKIES_FILE_BYTES:
                    await msg.reply_text("❌ `cookies.txt` is too large (max 2 MB).")
                    return
                try:
                    downloaded = await c.download_media(doc_msg, in_memory=True)
                    if downloaded is None:
                        raise ValueError("Failed to download document from Telegram.")
                    raw_bytes = downloaded.getvalue() if hasattr(downloaded, "getvalue") else bytes(downloaded)
                    _dest, total_cnt, yt_cnt = save_cookies_file(settings, raw_bytes)
                except ValueError as exc:
                    await msg.reply_text(f"❌ Invalid `cookies.txt`: `{exc}`")
                    return
                except Exception as exc:
                    logger.exception("Failed saving cookies.txt: %s", exc)
                    await msg.reply_text(f"❌ Failed to save `cookies.txt`: `{exc}`")
                    return

                explicit = settings.ytdlp_cookies_file.strip()
                override_note = (
                    f"\n⚠️ Note: `YTDLP_COOKIES_FILE` is set in `.env` and takes priority while that file exists."
                    if explicit and settings.resolved_cookies_file != (settings.cookies_dir_path / "cookies.txt")
                    else ""
                )
                await msg.reply_text(
                    f"✅ **Saved `cookies.txt`**\n"
                    f"├ Total cookies: **{total_cnt}**\n"
                    f"└ YouTube/Google cookies: **{yt_cnt}**"
                    f"{override_note}",
                    disable_web_page_preview=True,
                )
                return

            info = get_cookies_status(settings)
            if info is None:
                await msg.reply_text(
                    "🍪 **No `cookies.txt` configured.**\n\n"
                    "To authenticate `yt-dlp` & `spotDL` on YouTube:\n"
                    "1. Export YouTube cookies in **Netscape `cookies.txt`** format "
                    "(e.g. using *Get cookies.txt LOCALLY* browser extension).\n"
                    "2. Send the file here with caption `/cookies` (or reply to it with `/cookies`).\n\n"
                    "Alternatively, mount it and set `YTDLP_COOKIES_FILE` in `.env` "
                    "or place `cookies.txt` in the project root.",
                    disable_web_page_preview=True,
                )
                return

            await msg.reply_text(
                f"🍪 **Active `cookies.txt`**\n"
                f"├ Source: `{info.source_label}`\n"
                f"├ Size: `{info.size_bytes}` bytes\n"
                f"├ Cookies: **{info.total_cookies}** (**{info.youtube_cookies}** YouTube/Google)\n"
                f"└ Updated: `{info.updated_at}`\n\n"
                "Send a new file with caption `/cookies` to replace, or `/clearcookies` to remove uploaded cookies.",
                disable_web_page_preview=True,
            )

        @client.on_message(filters.command(["clearcookies", "delcookies"]))
        async def _on_clear_cookies(_c, msg):
            if await _guard(msg) is None:
                return
            if not _is_private_chat(msg):
                await msg.reply_text("🔒 Please use `/clearcookies` in a **private chat** with the bot.")
                return
            removed = clear_uploaded_cookies(settings)
            remaining = get_cookies_status(settings)
            if removed:
                extra = (
                    f"\n⚠️ `{remaining.source_label}` is still active."
                    if remaining is not None
                    else ""
                )
                await msg.reply_text(f"🗑️ Removed uploaded `cookies.txt`.{extra}")
            else:
                extra = (
                    f" (`{remaining.source_label}` is configured externally and was not removed.)"
                    if remaining is not None
                    else ""
                )
                await msg.reply_text(f"No uploaded `cookies.txt` found.{extra}")

        async def _show_web_search(status_msg, uid: int, query: str, quality: str, force: bool, header_prefix: str = "") -> None:
            try:
                web_results: List[WebSearchResult] = await manager.web_downloader.search(query, limit=8)
            except Exception as exc:
                await status_msg.edit_text(f"{header_prefix}❌ Web / YouTube Music search failed:\n`{exc}`")
                return

            if not web_results:
                await status_msg.edit_text(f"{header_prefix}No web results found for `{query}`.")
                return

            token = store.put(
                _CachedInteraction(
                    kind="web_search",
                    payload=web_results,
                    user_id=uid,
                    quality=quality,
                    force=force,
                )
            )
            rows = []
            for idx, item in enumerate(web_results):
                icon = "💿" if item.kind == "album" else "🎵"
                label = f"{icon} {idx + 1}. {item.title}"
                if item.subtitle:
                    label = f"{label} ({item.subtitle})"
                rows.append(
                    [InlineKeyboardButton(label[:60], callback_data=f"web:pick:{token}:{idx}")]
                )
            rows.append([InlineKeyboardButton("❌ Close", callback_data="src:close")])
            await status_msg.edit_text(
                f"{header_prefix}🌐 **YouTube Music results for** `{query}`:",
                reply_markup=InlineKeyboardMarkup(rows),
                disable_web_page_preview=True,
            )

        async def _run_mass_or_web_search(
            status_msg,
            uid: int,
            query: str,
            quality: str,
            force: bool,
        ) -> None:
            try:
                results = await manager.masstamilan.search(query, limit=8)
            except MasstamilanBlockedError:
                await _show_web_search(
                    status_msg,
                    uid,
                    query,
                    quality,
                    force,
                    header_prefix="⚠️ _Masstamilan.dev is Cloudflare-protected (HTTP 403); using YouTube Music instead._\n\n",
                )
                return
            except Exception as exc:
                await status_msg.edit_text(f"❌ Masstamilan search failed:\n`{exc}`")
                return

            if not results:
                await _show_web_search(
                    status_msg,
                    uid,
                    query,
                    quality,
                    force,
                    header_prefix=f"No Masstamilan results for `{query}`; showing YouTube Music:\n\n",
                )
                return

            token = store.put(
                _CachedInteraction(
                    kind="search",
                    payload=results,
                    user_id=uid,
                    quality=quality,
                    force=force,
                )
            )
            rows = []
            for idx, item in enumerate(results):
                label = f"{idx + 1}. {item.title}"
                if item.subtitle:
                    label = f"{label} ({item.subtitle})"
                rows.append(
                    [InlineKeyboardButton(label[:60], callback_data=f"mass:pick:{token}:{idx}")]
                )
            rows.append([InlineKeyboardButton("❌ Close", callback_data="src:close")])
            await status_msg.edit_text(
                f"🎼 **Masstamilan results for** `{query}`:",
                reply_markup=InlineKeyboardMarkup(rows),
                disable_web_page_preview=True,
            )

        async def _handle_mass_input(msg, uid: int, query_or_url: str, quality: str, force: bool) -> None:
            if is_masstamilan_url(query_or_url):
                status_msg = await msg.reply_text("🔎 Fetching Masstamilan album details...")
                try:
                    album = await manager.masstamilan.fetch_album(query_or_url)
                except MasstamilanBlockedError:
                    derived_q = extract_masstamilan_query(query_or_url)
                    await _show_web_search(
                        status_msg,
                        uid,
                        derived_q,
                        quality,
                        force,
                        header_prefix="⚠️ _Masstamilan.dev is Cloudflare-protected (HTTP 403); searched YouTube Music instead._\n\n",
                    )
                    return
                except Exception as exc:
                    await status_msg.edit_text(f"❌ Failed to fetch Masstamilan page:\n`{exc}`")
                    return

                if quality != "auto":
                    await manager.enqueue(
                        user_id=uid,
                        chat_id=msg.chat.id,
                        source="masstamilan",
                        query_or_url=album.url,
                        title=album.title,
                        quality=quality,
                        force=force,
                        preloaded_album=album,
                    )
                    await _show_live_status(status_msg, edit=True)
                    return

                token = store.put(
                    _CachedInteraction(kind="album", payload=album, user_id=uid, force=force)
                )
                text, markup = _build_album_quality_reply(album, token)
                await status_msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
                return

            status_msg = await msg.reply_text(f"🔎 Searching Tamil/Web albums for `{query_or_url}`...")
            await _run_mass_or_web_search(status_msg, uid, query_or_url, quality, force)

        @client.on_message(filters.command(["dl", "leech", "l"]))
        async def _on_dl(_c, msg):
            uid = await _guard(msg)
            if uid is None:
                return
            query, quality, force = parse_command_args(msg.text)
            if not query:
                await msg.reply_text("Usage: `/dl <spotify_youtube_or_masstamilan_url_or_query> [-q flac|320|128|zip] [-f]`")
                return

            if is_spotify_url(query):
                await manager.enqueue(
                    user_id=uid,
                    chat_id=msg.chat.id,
                    source="spotify",
                    query_or_url=query,
                    quality=quality,
                    force=force,
                )
                await _show_live_status(msg, edit=False)
                return

            if is_youtube_url(query):
                await manager.enqueue(
                    user_id=uid,
                    chat_id=msg.chat.id,
                    source="web",
                    query_or_url=query,
                    quality=quality,
                    force=force,
                )
                await _show_live_status(msg, edit=False)
                return

            if is_masstamilan_url(query):
                await _handle_mass_input(msg, uid, query, quality, force)
                return

            token = store.put(
                _CachedInteraction(
                    kind="query",
                    payload=query,
                    user_id=uid,
                    quality=quality,
                    force=force,
                )
            )
            markup = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("🎵 Search Web / Tamil", callback_data=f"src:mass:{token}"),
                        InlineKeyboardButton("💚 Download Spotify", callback_data=f"src:sp:{token}"),
                    ],
                    [InlineKeyboardButton("❌ Cancel", callback_data="src:close")],
                ]
            )
            await msg.reply_text(
                f"Choose source for `{query}`:",
                reply_markup=markup,
                disable_web_page_preview=True,
            )

        @client.on_message(filters.command(["ytm", "web"]))
        async def _on_ytm(_c, msg):
            uid = await _guard(msg)
            if uid is None:
                return
            query, quality, force = parse_command_args(msg.text)
            if not query:
                await msg.reply_text("Usage: `/ytm <youtube_music_url_or_search_query> [-q flac|320|128] [-f]`")
                return
            if is_youtube_url(query):
                await manager.enqueue(
                    user_id=uid,
                    chat_id=msg.chat.id,
                    source="web",
                    query_or_url=query,
                    quality=quality,
                    force=force,
                )
                await _show_live_status(msg, edit=False)
                return
            status_msg = await msg.reply_text(f"🔎 Searching YouTube Music for `{query}`...")
            await _show_web_search(status_msg, uid, query, quality, force)

        @client.on_message(filters.command(["spotify", "sp"]))
        async def _on_spotify(_c, msg):
            uid = await _guard(msg)
            if uid is None:
                return
            query, quality, force = parse_command_args(msg.text)
            if not query:
                await msg.reply_text("Usage: `/spotify <spotify_url_or_song_query> [-q flac|320] [-f]`")
                return

            await manager.enqueue(
                user_id=uid,
                chat_id=msg.chat.id,
                source="spotify",
                query_or_url=query,
                quality=quality,
                force=force,
            )
            await _show_live_status(msg, edit=False)

        @client.on_message(filters.command(["mass", "mt", "search"]))
        async def _on_mass(_c, msg):
            uid = await _guard(msg)
            if uid is None:
                return
            query, quality, force = parse_command_args(msg.text)
            if not query:
                await msg.reply_text("Usage: `/mass <masstamilan_url_or_movie_name> [-q 320|128|zip] [-f]`")
                return
            await _handle_mass_input(msg, uid, query, quality, force)

        @client.on_message(filters.command(["status"]))
        async def _on_status(_c, msg):
            if await _guard(msg) is None:
                return
            await _show_live_status(msg, edit=False)

        @client.on_message(filters.command(["cancel"]))
        async def _on_cancel(_c, msg):
            if await _guard(msg) is None:
                return
            arg, _, _ = parse_command_args(msg.text)
            gid = arg.split()[0] if arg else ""
            if not gid and getattr(msg, "reply_to_message", None):
                replied_text = getattr(msg.reply_to_message, "text", "") or ""
                m = re.search(r"GID:\s*`?([a-f0-9]{8})`?", replied_text, re.IGNORECASE)
                if m:
                    gid = m.group(1)
            if not gid:
                active = manager.list_active_tasks()
                if len(active) == 1:
                    gid = active[0].gid

            if not gid:
                await msg.reply_text("Specify a GID (`/cancel <gid>`) or reply to a task message.")
                return

            if await manager.cancel_task(gid):
                await msg.reply_text(f"🛑 Cancelling task `{gid}`...")
            else:
                await msg.reply_text(f"No active/queued task found with GID `{gid}`.")

        @client.on_message(filters.command(["cancelall"]))
        async def _on_cancel_all(_c, msg):
            if await _guard(msg) is None:
                return
            count = await manager.cancel_all()
            await msg.reply_text(f"🛑 Cancelled **{count}** active/queued task(s).")

        @client.on_message(filters.command(["queue"]))
        async def _on_queue(_c, msg):
            if await _guard(msg) is None:
                return
            jobs = await manager.get_recent_jobs(limit=10)
            if not jobs:
                await msg.reply_text("📭 No download jobs recorded yet.")
                return
            lines = ["📜 **Recent & Queued Download Jobs:**\n"]
            for j in jobs:
                lines.append(
                    f"• `{j.gid}` [{j.source}] **{j.title or j.query_or_url[:40]}** — `{j.status}` "
                    f"(↑{j.uploaded_tracks} / skip {j.skipped_duplicates} / err {j.failed_tracks})"
                )
            await msg.reply_text("\n".join(lines), disable_web_page_preview=True)

        @client.on_callback_query()
        async def _on_callback(_c, cq):
            uid = getattr(getattr(cq, "from_user", None), "id", None)
            if not _is_authorized(settings, uid):
                await cq.answer("Unauthorized.", show_alert=True)
                return

            data = cq.data or ""
            msg = cq.message

            if data == "src:close":
                await cq.answer()
                await msg.delete()
                return

            if data == "dl:close":
                manager.unregister_status_message(msg.chat.id, msg.id)
                await cq.answer("Closed")
                with suppress(Exception):
                    await msg.delete()
                return

            if data == "dl:refresh":
                try:
                    await _show_live_status(msg, edit=True)
                except Exception:
                    pass
                await cq.answer("Refreshed")
                return

            if data == "dl:status":
                await _show_live_status(msg, edit=False)
                await cq.answer()
                return

            if data == "dl:cancelall":
                cnt = await manager.cancel_all()
                await cq.answer(f"Cancelled {cnt} task(s).")
                text = manager.format_status_board()
                markup = manager.build_status_markup()
                try:
                    await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
                except Exception:
                    pass
                return

            if data.startswith("dl:cancel:"):
                gid = data.split(":", 2)[2]
                ok = await manager.cancel_task(gid)
                await cq.answer("Cancelling..." if ok else "Task already finished.")
                text = manager.format_status_board()
                markup = manager.build_status_markup()
                try:
                    await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
                except Exception:
                    pass
                return

            if data.startswith("src:sp:"):
                token = data.split(":", 2)[2]
                entry = store.get(token)
                if entry is None:
                    await cq.answer("Selection expired. Run command again.", show_alert=True)
                    return
                await manager.enqueue(
                    user_id=uid,
                    chat_id=msg.chat.id,
                    source="spotify",
                    query_or_url=str(entry.payload),
                    quality=entry.quality,
                    force=entry.force,
                )
                await _show_live_status(msg, edit=True)
                await cq.answer("Queued via Spotify")
                return

            if data.startswith("src:mass:"):
                token = data.split(":", 2)[2]
                entry = store.get(token)
                if entry is None:
                    await cq.answer("Selection expired. Run command again.", show_alert=True)
                    return
                await cq.answer("Searching...")
                await msg.edit_text(f"🔎 Searching Tamil/Web albums for `{entry.payload}`...")
                await _run_mass_or_web_search(
                    msg,
                    uid,
                    str(entry.payload),
                    entry.quality,
                    entry.force,
                )
                return

            if data.startswith("web:pick:"):
                _, _, token, idx_str = data.split(":", 3)
                entry = store.get(token)
                if entry is None or not isinstance(entry.payload, list):
                    await cq.answer("Search expired. Please search again.", show_alert=True)
                    return
                idx = int(idx_str)
                if idx < 0 or idx >= len(entry.payload):
                    await cq.answer("Invalid selection.", show_alert=True)
                    return
                picked_web: WebSearchResult = entry.payload[idx]
                await cq.answer("Loading details...")
                if picked_web.kind == "album":
                    await msg.edit_text(f"🔎 Loading album `{picked_web.title}`...")
                    try:
                        web_alb: WebAlbum = await manager.web_downloader.fetch_album(picked_web.target)
                    except Exception as exc:
                        await msg.edit_text(f"❌ Failed to load album:\n`{exc}`")
                        return
                    alb_token = store.put(
                        _CachedInteraction(
                            kind="web_target",
                            payload=(web_alb.playlist_url, web_alb.title),
                            user_id=uid,
                            force=entry.force,
                        )
                    )
                    text, markup = _build_web_quality_reply(
                        web_alb.title,
                        web_alb.artist,
                        web_alb.year,
                        web_alb.track_count,
                        alb_token,
                    )
                    await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
                    return

                trk_token = store.put(
                    _CachedInteraction(
                        kind="web_target",
                        payload=(picked_web.target, picked_web.title),
                        user_id=uid,
                        force=entry.force,
                    )
                )
                text, markup = _build_web_quality_reply(
                    picked_web.title,
                    picked_web.artist,
                    picked_web.year,
                    None,
                    trk_token,
                )
                await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
                return

            if data.startswith("web:q:"):
                _, _, token, q_choice = data.split(":", 3)
                entry = store.get(token)
                if entry is None or not isinstance(entry.payload, tuple):
                    await cq.answer("Menu expired. Please search again.", show_alert=True)
                    return
                target_url, title = entry.payload
                await manager.enqueue(
                    user_id=uid,
                    chat_id=msg.chat.id,
                    source="web",
                    query_or_url=target_url,
                    title=title,
                    quality=q_choice,
                    force=entry.force,
                )
                await _show_live_status(msg, edit=True)
                await cq.answer("Task added!")
                return

            if data.startswith("mass:pick:"):
                _, _, token, idx_str = data.split(":", 3)
                entry = store.get(token)
                if entry is None or not isinstance(entry.payload, list):
                    await cq.answer("Search expired. Please search again.", show_alert=True)
                    return
                idx = int(idx_str)
                if idx < 0 or idx >= len(entry.payload):
                    await cq.answer("Invalid selection.", show_alert=True)
                    return
                picked: MassSearchResult = entry.payload[idx]
                await cq.answer("Loading album...")
                await msg.edit_text(f"🔎 Loading `{picked.title}`...")
                try:
                    album = await manager.masstamilan.fetch_album(picked.url)
                except Exception as exc:
                    await msg.edit_text(f"❌ Failed to load album:\n`{exc}`")
                    return

                alb_token = store.put(
                    _CachedInteraction(
                        kind="album",
                        payload=album,
                        user_id=uid,
                        force=entry.force,
                    )
                )
                text, markup = _build_album_quality_reply(album, alb_token)
                await msg.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
                return

            if data.startswith("mass:q:"):
                _, _, token, q_choice = data.split(":", 3)
                entry = store.get(token)
                if entry is None or not isinstance(entry.payload, MassAlbum):
                    await cq.answer("Album menu expired. Please fetch again.", show_alert=True)
                    return
                album = entry.payload
                await manager.enqueue(
                    user_id=uid,
                    chat_id=msg.chat.id,
                    source="masstamilan",
                    query_or_url=album.url,
                    title=album.title,
                    quality=q_choice,
                    force=entry.force,
                    preloaded_album=album,
                )
                await _show_live_status(msg, edit=True)
                await cq.answer("Task added!")
                return

            await cq.answer()

    telegram.set_bot_registrar(_attach)
