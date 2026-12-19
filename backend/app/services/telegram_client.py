"""Telegram MTProto client wrapper using Pyrofork with a mockable interface."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
import logging
from pathlib import Path
from typing import AsyncIterator, Callable, Dict, List, Optional, Protocol, Union

from app.config import Settings

logger = logging.getLogger(__name__)


class TelegramUnavailableError(RuntimeError):
    """Raised when Telegram client is not configured or not connected."""


class TelegramMessageNotFoundError(FileNotFoundError):
    """Raised when a Telegram message was deleted or has no media."""


@dataclass
class TelegramMediaInfo:
    """Normalized media payload extracted from a Telegram message."""

    message_id: int
    chat_id: int
    is_empty: bool = False
    is_audio: bool = False
    file_id: Optional[str] = None
    file_unique_id: Optional[str] = None
    file_name: Optional[str] = None
    title: Optional[str] = None
    performer: Optional[str] = None
    caption: Optional[str] = None
    duration: Optional[int] = None
    file_size: Optional[int] = None
    mime_type: Optional[str] = None
    has_thumb: bool = False
    thumb_file_id: Optional[str] = None


@dataclass
class TelegramChannelInfo:
    """Basic metadata about an accessible Telegram channel."""

    chat_id: int
    title: str
    username: Optional[str] = None
    accessible: bool = True
    error: Optional[str] = None


@dataclass
class TelegramStatus:
    """Current Telegram client connection state."""

    configured: bool
    connected: bool
    mode: str  # "user", "bot", or "unconfigured"
    account_name: Optional[str] = None
    username: Optional[str] = None
    channels: List[TelegramChannelInfo] = field(default_factory=list)
    last_error: Optional[str] = None


class TelegramProvider(Protocol):
    """Protocol implemented by both PyroforkTelegramClient and test mocks."""

    async def start(self) -> None: ...
    async def stop(self) -> None: ...
    async def get_status(self, channel_ids: List[Union[int, str]]) -> TelegramStatus: ...
    async def get_chat_info(self, chat_ref: Union[int, str]) -> TelegramChannelInfo: ...
    async def get_latest_message_id(self, chat_id: int) -> int: ...
    def iter_messages_range(
        self, chat_id: int, start_id: int, end_id: int, batch_size: int = 200
    ) -> AsyncIterator[TelegramMediaInfo]: ...
    async def get_message_media(self, chat_id: int, message_id: int) -> TelegramMediaInfo: ...
    async def download_media(
        self,
        chat_id: int,
        message_id: int,
        dest_path: Path,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Path: ...
    def iter_media_chunks(
        self, chat_id: int, message_id: int
    ) -> AsyncIterator[bytes]: ...
    async def download_thumbnail(
        self, chat_id: int, message_id: int, dest_path: Path
    ) -> Optional[Path]: ...
    async def upload_audio(
        self,
        chat_id: Union[int, str],
        file_path: Path,
        *,
        title: Optional[str] = None,
        performer: Optional[str] = None,
        duration: Optional[int] = None,
        thumb_path: Optional[Path] = None,
        caption: Optional[str] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> TelegramMediaInfo: ...


def _extract_media_info_from_message(msg, fallback_chat_id: int, msg_id: int) -> TelegramMediaInfo:
    """Convert a Pyrofork Message object into TelegramMediaInfo."""
    if msg is None or getattr(msg, "empty", False):
        return TelegramMediaInfo(message_id=msg_id, chat_id=fallback_chat_id, is_empty=True)

    chat_id = getattr(getattr(msg, "chat", None), "id", None) or fallback_chat_id
    audio = getattr(msg, "audio", None)
    document = getattr(msg, "document", None)
    voice = getattr(msg, "voice", None)

    media_obj = audio or document or voice
    if media_obj is None:
        return TelegramMediaInfo(message_id=msg.id, chat_id=chat_id, is_empty=False)

    thumbs = getattr(media_obj, "thumbs", None) or []
    thumb_id = thumbs[0].file_id if thumbs else None

    return TelegramMediaInfo(
        message_id=msg.id,
        chat_id=chat_id,
        is_empty=False,
        is_audio=bool(audio or voice),
        file_id=getattr(media_obj, "file_id", None),
        file_unique_id=getattr(media_obj, "file_unique_id", None),
        file_name=getattr(media_obj, "file_name", None)
        or (f"voice_{msg.id}.ogg" if voice else None),
        title=getattr(audio, "title", None) if audio else None,
        performer=getattr(audio, "performer", None) if audio else None,
        caption=getattr(msg, "caption", None),
        duration=getattr(media_obj, "duration", None),
        file_size=getattr(media_obj, "file_size", None),
        mime_type=getattr(media_obj, "mime_type", None),
        has_thumb=bool(thumb_id),
        thumb_file_id=thumb_id,
    )


class PyroforkTelegramClient:
    """Production MTProto Telegram client backed by Pyrofork.

    Supports:
    - User session (`TELEGRAM_SESSION_STRING`): full `get_chat_history` access to private channels.
    - Bot token fallback (`BOT_TOKEN`): bounded message-ID probing when user session is absent.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client = None
        self._bot_helper = None
        self._connected = False
        self._mode = "unconfigured"
        self._account_name: Optional[str] = None
        self._username: Optional[str] = None
        self._last_error: Optional[str] = None
        self._known_latest_ids: Dict[int, int] = {}
        self._on_peer_discovered: Optional[Callable[[], None]] = None
        self._bot_registrar: Optional[Callable[[object], None]] = None
        self._bot_connected: bool = False
        self._lock = asyncio.Lock()

    def set_on_peer_discovered(self, callback: Callable[[], None]) -> None:
        self._on_peer_discovered = callback

    def set_bot_registrar(self, callback: Callable[[object], None]) -> None:
        """Register additional bot command/callback handlers on the active bot client."""
        self._bot_registrar = callback

    def get_bot_client(self):
        """Return the Pyrofork Client handling Bot API updates and uploads, if active."""
        if self._mode == "user":
            return self._bot_helper if self._bot_connected else None
        if self._mode == "bot":
            return self._client if self._connected else None
        return None

    @property
    def is_configured(self) -> bool:
        has_api = bool(self.settings.api_id and self.settings.api_hash)
        has_auth = bool(self.settings.telegram_session_string or self.settings.bot_token)
        return has_api and has_auth

    def _create_clients(self, session_dir: Path, alt_port: bool) -> None:
        from pyrogram import Client  # Provided by pyrofork

        common_kwargs = {
            "api_id": self.settings.api_id,
            "api_hash": self.settings.api_hash,
            "proxy": self.settings.parsed_proxy,
            "alt_port": alt_port,
            "ipv6": self.settings.telegram_ipv6,
            "sleep_threshold": 15,
        }

        self._bot_helper = None
        self._bot_connected = False
        if self.settings.telegram_session_string:
            self._mode = "user"
            self._client = Client(
                name="music_user_session",
                session_string=self.settings.telegram_session_string,
                in_memory=True,
                no_updates=True,
                **common_kwargs,
            )
            if self.settings.bot_token:
                self._bot_helper = Client(
                    name="music_bot_ui_helper",
                    bot_token=self.settings.bot_token,
                    workdir=str(session_dir),
                    no_updates=False,
                    **common_kwargs,
                )
                self._register_bot_peer_handler(self._bot_helper)
                self._register_bot_command_handlers(self._bot_helper)
                if self._bot_registrar is not None:
                    self._bot_registrar(self._bot_helper)
        else:
            self._mode = "bot"
            self._client = Client(
                name="music_bot_session",
                bot_token=self.settings.bot_token,
                workdir=str(session_dir),
                no_updates=False,
                skip_updates=False,
                **common_kwargs,
            )
            self._register_bot_peer_handler(self._client)
            self._register_bot_command_handlers(self._client)
            if self._bot_registrar is not None:
                self._bot_registrar(self._client)

    async def start(self) -> None:
        async with self._lock:
            if self._connected and self._client is not None:
                return
            if not self.is_configured:
                self._mode = "unconfigured"
                self._connected = False
                self._bot_connected = False
                logger.info("Telegram credentials not configured; running in offline/unconfigured mode.")
                return

            session_dir = self.settings.cache_dir_path.resolve() / "session"
            session_dir.mkdir(parents=True, exist_ok=True)

            alt_port = self.settings.telegram_alt_port
            while True:
                self._create_clients(session_dir, alt_port=alt_port)
                try:
                    await self._client.start()
                    me = await self._client.get_me()
                    self._account_name = getattr(me, "first_name", None) or "Telegram"
                    self._username = getattr(me, "username", None)
                    self._connected = True
                    self._last_error = None
                    if self._mode == "user":
                        await self._warmup_user_peers()
                        if self._bot_helper is not None:
                            await self._bot_helper.start()
                            self._bot_connected = True
                            await self._configure_bot_menu(self._bot_helper)
                    else:
                        self._bot_connected = True
                        await self._configure_bot_menu(self._client)
                    logger.info(
                        "Connected to Telegram (%s mode, alt_port=%s) as %s",
                        self._mode,
                        alt_port,
                        self._username or self._account_name,
                    )
                    return
                except KeyError as exc:
                    if exc.args == (0,) and not alt_port:
                        logger.warning(
                            "MTProto port 443 handshake failed (KeyError: 0); retrying with alt_port=True (port 5222)..."
                        )
                        with suppress(Exception):
                            await self._client.disconnect()
                        alt_port = True
                        self._client = None
                        self._bot_helper = None
                        continue
                    self._connected = False
                    self._last_error = str(exc)
                    logger.exception("Failed to connect to Telegram: %s", exc)
                    self._client = None
                    self._bot_helper = None
                    return
                except Exception as exc:
                    self._connected = False
                    self._last_error = str(exc)
                    logger.exception("Failed to connect to Telegram: %s", exc)
                    self._client = None
                    self._bot_helper = None
                    return

    def _register_bot_peer_handler(self, client) -> None:
        """Capture channel peer access hashes & message IDs from incoming bot updates."""
        from pyrogram import filters

        @client.on_message(filters.channel | filters.forwarded)
        async def _on_peer_message(_client, msg):
            discovered_chat = None
            chat = getattr(msg, "chat", None)
            if chat and getattr(chat, "id", None) and msg.id:
                prev = self._known_latest_ids.get(chat.id, 0)
                if msg.id > prev:
                    self._known_latest_ids[chat.id] = msg.id
                if str(chat.id).startswith("-100"):
                    discovered_chat = chat

            fwd_origin = getattr(msg, "forward_origin", None)
            if fwd_origin is not None:
                fwd_chat = getattr(fwd_origin, "chat", None) or getattr(
                    fwd_origin, "sender_chat", None
                )
                fwd_mid = getattr(fwd_origin, "message_id", None)
            else:
                fwd_chat = getattr(msg, "forward_from_chat", None)
                fwd_mid = getattr(msg, "forward_from_message_id", None)
            if fwd_chat and getattr(fwd_chat, "id", None):
                discovered_chat = fwd_chat
                if fwd_mid and fwd_mid > self._known_latest_ids.get(fwd_chat.id, 0):
                    self._known_latest_ids[fwd_chat.id] = fwd_mid
                try:
                    await msg.reply_text(
                        f"Linked channel {getattr(fwd_chat, 'title', fwd_chat.id)} ({fwd_chat.id}). Syncing library..."
                    )
                except Exception:
                    pass

            if discovered_chat is not None:
                logger.info(
                    "Cached MTProto peer for channel %s (%s)",
                    discovered_chat.id,
                    getattr(discovered_chat, "title", ""),
                )
                if self._on_peer_discovered:
                    self._on_peer_discovered()

    def build_open_reply(self) -> tuple[str, Optional[object]]:
        """Build message text and inline keyboard for /open and /start bot commands."""
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

        url = self.settings.web_app_url.strip()
        if not url:
            return (
                "Isaimini Web UI URL is not configured yet.\n\n"
                "Set `WEB_APP_URL=https://your-domain.com` in `.env` (or use a quick HTTPS tunnel "
                "like `cloudflared tunnel --url http://127.0.0.1:8000`) and restart the server.\n\n"
                "Telegram Mini Apps and inline buttons require a public HTTPS URL.",
                None,
            )

        if url.startswith("https://"):
            markup = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("Open Mini App", web_app=WebAppInfo(url=url))],
                    [InlineKeyboardButton("Open in Browser", url=url)],
                ]
            )
            return ("Tap below to open your Isaimini music player:", markup)

        # Non-HTTPS URL (e.g. local/plain HTTP): Telegram rejects localhost/HTTP in WebAppInfo
        is_local = "localhost" in url or "127.0.0.1" in url
        if not is_local and url.startswith("http://"):
            markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton("Open Web Player", url=url)]]
            )
            return (
                "Tap below to open Isaimini (Telegram Mini App requires HTTPS):",
                markup,
            )

        return (
            f"Isaimini local URL: `{url}`\n\n"
            "Telegram Mini Apps and inline URL buttons require an `https://` URL. "
            "Expose port 8000 over HTTPS (Caddy domain or Cloudflare Tunnel) and set `WEB_APP_URL` in `.env`.",
            None,
        )

    def _register_bot_command_handlers(self, client) -> None:
        """Register /start and /open handlers to launch the Isaimini Web UI / Mini App."""
        from pyrogram import filters

        @client.on_message(filters.private & filters.command(["start", "open"]))
        async def _on_open_command(_client, msg):
            admin_id = self.settings.admin_user_id
            uid = getattr(getattr(msg, "from_user", None), "id", None)
            if admin_id is not None and uid != admin_id:
                await msg.reply_text("Unauthorized. This is a private Isaimini bot.")
                return

            text, markup = self.build_open_reply()
            try:
                await msg.reply_text(text, reply_markup=markup, disable_web_page_preview=True)
            except Exception as exc:
                logger.warning("Failed to send /open keyboard (%s); falling back to text.", exc)
                url = self.settings.web_app_url.strip()
                fallback = f"Open Isaimini: {url}" if url else text
                await msg.reply_text(fallback, disable_web_page_preview=True)

    async def _configure_bot_menu(self, client) -> None:
        """Register bot commands and persistent Mini App menu button when WEB_APP_URL is HTTPS."""
        from pyrogram.types import BotCommand, MenuButtonWebApp, WebAppInfo

        try:
            await client.set_bot_commands(
                [
                    BotCommand("dl", "Download from Spotify, YouTube Music, or Masstamilan"),
                    BotCommand("spotify", "Download track/album/playlist from Spotify"),
                    BotCommand("mass", "Search Tamil/Web albums (Masstamilan + YTM fallback)"),
                    BotCommand("ytm", "Search or download from YouTube Music"),
                    BotCommand("search", "Search songs/albums interactively"),
                    BotCommand("status", "Show live download & upload status"),
                    BotCommand("cancel", "Cancel a running task by ID"),
                    BotCommand("cancelall", "Cancel all active and queued tasks"),
                    BotCommand("queue", "Show queued and recent download jobs"),
                    BotCommand("cookies", "Upload or check yt-dlp cookies.txt (DM only)"),
                    BotCommand("clearcookies", "Delete uploaded cookies.txt (DM only)"),
                    BotCommand("open", "Open Isaimini Music Player"),
                    BotCommand("help", "Show downloader bot commands"),
                ]
            )
        except Exception as exc:
            logger.debug("Could not set bot commands: %s", exc)

        url = self.settings.web_app_url.strip()
        if url.startswith("https://"):
            try:
                await client.set_chat_menu_button(
                    menu_button=MenuButtonWebApp(text="Isaimini", web_app=WebAppInfo(url=url))
                )
            except Exception as exc:
                logger.debug("Could not set chat menu button: %s", exc)

    async def _warmup_user_peers(self) -> None:
        """Populate Pyrofork's in-memory peer cache so private channel IDs resolve cleanly."""
        if self._client is None or self._mode != "user":
            return
        try:
            async for _ in self._client.get_dialogs(limit=200):
                pass
        except Exception as exc:
            logger.debug("Peer cache warmup skipped: %s", exc)

    async def stop(self) -> None:
        async with self._lock:
            if self._bot_helper is not None:
                try:
                    await self._bot_helper.stop()
                except Exception as exc:
                    logger.warning("Error while stopping bot UI helper: %s", exc)
                self._bot_helper = None
            if self._client is not None and self._connected:
                try:
                    await self._client.stop()
                except Exception as exc:
                    logger.warning("Error while stopping Telegram client: %s", exc)
            self._connected = False
            self._bot_connected = False
            self._client = None

    def _require_client(self):
        if not self._connected or self._client is None:
            raise TelegramUnavailableError(
                self._last_error or "Telegram client is not connected."
            )
        return self._client

    async def get_chat_info(self, chat_ref: Union[int, str]) -> TelegramChannelInfo:
        client = self._require_client()
        try:
            chat = await client.get_chat(chat_ref)
            return TelegramChannelInfo(
                chat_id=chat.id,
                title=getattr(chat, "title", None) or getattr(chat, "first_name", None) or str(chat.id),
                username=getattr(chat, "username", None),
                accessible=True,
            )
        except Exception as exc:
            # In user mode, retry once after refreshing dialog peers
            if self._mode == "user" and "CHANNEL_INVALID" in str(exc):
                await self._warmup_user_peers()
                try:
                    chat = await client.get_chat(chat_ref)
                    return TelegramChannelInfo(
                        chat_id=chat.id,
                        title=getattr(chat, "title", None) or str(chat.id),
                        username=getattr(chat, "username", None),
                        accessible=True,
                    )
                except Exception as retry_exc:
                    exc = retry_exc

            err_msg = str(exc)
            if self._mode == "bot" and (
                "CHANNEL_INVALID" in err_msg or "PEER_ID_INVALID" in err_msg
            ):
                bot_api_info = await self._probe_bot_http_get_chat(chat_ref)
                if bot_api_info.get("username"):
                    try:
                        chat = await client.get_chat(bot_api_info["username"])
                        return TelegramChannelInfo(
                            chat_id=chat.id,
                            title=getattr(chat, "title", None) or str(chat.id),
                            username=getattr(chat, "username", None),
                            accessible=True,
                        )
                    except Exception:
                        pass

                if bot_api_info.get("ok") is False:
                    err_msg = (
                        f"Bot API error for {chat_ref}: {bot_api_info.get('description')}. "
                        "Ensure the channel ID is correct and the bot is added as an Admin in that channel."
                    )
                elif bot_api_info.get("ok") is True:
                    title = bot_api_info.get("title") or str(chat_ref)
                    err_msg = (
                        f"Channel '{title}' ({chat_ref}) is accessible to the bot, but MTProto peer cache "
                        "needs 1 update to obtain its access_hash: forward one message from that channel "
                        f"to @{self._username or 'your bot'} (or post/edit any message in the channel) "
                        "while the server is running—sync will start automatically."
                    )
                else:
                    err_msg = (
                        f"{err_msg} — Forward one message from {chat_ref} to "
                        f"@{self._username or 'your bot'} (or use TELEGRAM_SESSION_STRING)."
                    )
            numeric_id = chat_ref if isinstance(chat_ref, int) else 0
            return TelegramChannelInfo(
                chat_id=numeric_id,
                title=str(chat_ref),
                accessible=False,
                error=err_msg,
            )

    async def _probe_bot_http_get_chat(self, chat_ref: Union[int, str]) -> Dict:
        """Query Telegram Bot HTTP API getChat to diagnose membership or resolve @username."""
        if not self.settings.bot_token:
            return {}
        import httpx

        url = f"https://api.telegram.org/bot{self.settings.bot_token}/getChat"
        try:
            async with httpx.AsyncClient(timeout=5.0) as http:
                resp = await http.get(url, params={"chat_id": str(chat_ref)})
                data = resp.json()
        except Exception:
            return {}

        if not isinstance(data, dict):
            return {}
        if data.get("ok") and isinstance(data.get("result"), dict):
            result = data["result"]
            return {
                "ok": True,
                "title": result.get("title"),
                "username": result.get("username"),
            }
        return {
            "ok": False,
            "description": data.get("description", "Unknown Bot API error"),
        }

    async def get_status(self, channel_ids: List[Union[int, str]]) -> TelegramStatus:
        channels: List[TelegramChannelInfo] = []
        if self._connected and self._client is not None:
            for ch in channel_ids:
                channels.append(await self.get_chat_info(ch))
        return TelegramStatus(
            configured=self.is_configured,
            connected=self._connected,
            mode=self._mode,
            account_name=self._account_name,
            username=self._username,
            channels=channels,
            last_error=self._last_error,
        )

    async def get_latest_message_id(self, chat_id: int) -> int:
        client = self._require_client()
        if self._mode == "user":
            async for msg in client.get_chat_history(chat_id, limit=1):
                return msg.id
            return 0

        # Bot mode fallback: bots cannot call get_chat_history; probe exponentially then binary search.
        known = self._known_latest_ids.get(chat_id, 0)

        # First check 1..200 in one call (handles channels where early messages were deleted)
        low = known
        if low == 0:
            first_batch = await client.get_messages(chat_id, list(range(1, 201)))
            non_empty = [m.id for m in first_batch if m is not None and not getattr(m, "empty", False)]
            if non_empty:
                low = max(non_empty)

        probe = max(201, low * 2 if low > 0 else 201)
        while probe <= 1_000_000:
            batch = list(range(probe, probe + 20))
            msgs = await client.get_messages(chat_id, batch)
            if any(m is not None and not getattr(m, "empty", False) for m in msgs):
                low = probe
                probe *= 2
            else:
                break

        if low == 0:
            return 0

        high = probe
        best = low
        while low <= high:
            mid = (low + high) // 2
            batch = list(range(mid, min(mid + 10, high + 1)))
            msgs = await client.get_messages(chat_id, batch)
            non_empty = [m.id for m in msgs if m is not None and not getattr(m, "empty", False)]
            if non_empty:
                best = max(best, max(non_empty))
                low = max(non_empty) + 1
            else:
                high = mid - 1
        return best

    async def iter_messages_range(
        self, chat_id: int, start_id: int, end_id: int, batch_size: int = 200
    ) -> AsyncIterator[TelegramMediaInfo]:
        from pyrogram.errors import FloodWait

        client = self._require_client()
        if end_id < start_id or start_id < 1:
            return

        current = start_id
        while current <= end_id:
            batch_end = min(end_id, current + batch_size - 1)
            ids = list(range(current, batch_end + 1))

            while True:
                try:
                    messages = await client.get_messages(chat_id, ids)
                    break
                except FloodWait as fw:
                    logger.warning("FloodWait of %ss during get_messages", fw.value)
                    await asyncio.sleep(fw.value + 1)

            if not isinstance(messages, list):
                messages = [messages]

            by_id = {m.id: m for m in messages if m is not None}
            for mid in ids:
                yield _extract_media_info_from_message(by_id.get(mid), chat_id, mid)

            current = batch_end + 1

    async def get_message_media(self, chat_id: int, message_id: int) -> TelegramMediaInfo:
        from pyrogram.errors import FloodWait

        client = self._require_client()
        while True:
            try:
                msg = await client.get_messages(chat_id, message_id)
                break
            except FloodWait as fw:
                await asyncio.sleep(fw.value + 1)

        info = _extract_media_info_from_message(msg, chat_id, message_id)
        if info.is_empty or not info.file_id:
            raise TelegramMessageNotFoundError(
                f"Message {message_id} in chat {chat_id} was deleted or has no media"
            )
        return info

    async def download_media(
        self,
        chat_id: int,
        message_id: int,
        dest_path: Path,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        from pyrogram.errors import FileReferenceExpired, FloodWait

        client = self._require_client()
        dest_path = dest_path.resolve()
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        for attempt in range(3):
            try:
                msg = await client.get_messages(chat_id, message_id)
                if msg is None or getattr(msg, "empty", False):
                    raise TelegramMessageNotFoundError(
                        f"Message {message_id} in chat {chat_id} no longer exists"
                    )
                if not any(getattr(msg, k, None) for k in ("audio", "document", "voice")):
                    raise TelegramMessageNotFoundError(
                        f"Message {message_id} in chat {chat_id} contains no audio media"
                    )

                downloaded = await client.download_media(
                    msg,
                    file_name=str(dest_path),
                    progress=progress_cb,
                )
                if not downloaded or not Path(downloaded).exists():
                    raise RuntimeError("Telegram download returned empty file")
                return Path(downloaded)
            except FloodWait as fw:
                logger.warning("FloodWait (%ss) while downloading message %s", fw.value, message_id)
                await asyncio.sleep(fw.value + 1)
            except FileReferenceExpired:
                if attempt == 2:
                    raise
                logger.info("File reference expired for message %s; refreshing...", message_id)
                await asyncio.sleep(0.5)

        raise RuntimeError(f"Failed to download message {message_id} after retries")

    async def iter_media_chunks(
        self, chat_id: int, message_id: int
    ) -> AsyncIterator[bytes]:
        """Yield 1 MiB audio chunks sequentially from Telegram MTProto for progressive streaming."""
        from pyrogram.errors import FileReferenceExpired, FloodWait

        client = self._require_client()
        chunks_yielded = 0

        for attempt in range(3):
            try:
                msg = await client.get_messages(chat_id, message_id)
                if msg is None or getattr(msg, "empty", False):
                    raise TelegramMessageNotFoundError(
                        f"Message {message_id} in chat {chat_id} no longer exists"
                    )
                if not any(getattr(msg, k, None) for k in ("audio", "document", "voice")):
                    raise TelegramMessageNotFoundError(
                        f"Message {message_id} in chat {chat_id} contains no audio media"
                    )

                async for chunk in client.stream_media(msg, offset=chunks_yielded):
                    if chunk:
                        chunks_yielded += 1
                        yield chunk
                return
            except FloodWait as fw:
                logger.warning("FloodWait (%ss) while streaming message %s", fw.value, message_id)
                await asyncio.sleep(fw.value + 1)
            except FileReferenceExpired:
                if attempt == 2:
                    raise
                logger.info("File reference expired for message %s; refreshing...", message_id)
                await asyncio.sleep(0.5)

        raise RuntimeError(f"Failed to stream message {message_id} after retries")

    async def download_thumbnail(
        self, chat_id: int, message_id: int, dest_path: Path
    ) -> Optional[Path]:
        client = self._require_client()
        try:
            msg = await client.get_messages(chat_id, message_id)
            if msg is None or getattr(msg, "empty", False):
                return None
            media = getattr(msg, "audio", None) or getattr(msg, "document", None)
            thumbs = getattr(media, "thumbs", None) if media else None
            if not thumbs:
                return None
            dest_path = dest_path.resolve()
            dest_path.parent.mkdir(parents=True, exist_ok=True)
            out = await client.download_media(thumbs[0].file_id, file_name=str(dest_path))
            return Path(out) if out and Path(out).exists() else None
        except Exception as exc:
            logger.debug("Thumbnail download skipped for %s/%s: %s", chat_id, message_id, exc)
            return None

    async def upload_audio(
        self,
        chat_id: Union[int, str],
        file_path: Path,
        *,
        title: Optional[str] = None,
        performer: Optional[str] = None,
        duration: Optional[int] = None,
        thumb_path: Optional[Path] = None,
        caption: Optional[str] = None,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> TelegramMediaInfo:
        """Upload an audio file to a Telegram channel using the bot client."""
        from pyrogram import enums
        from pyrogram.errors import FloodWait

        bot_client = self.get_bot_client()
        if bot_client is None:
            raise TelegramUnavailableError(
                "Telegram Bot client is not active. Configure BOT_TOKEN to upload via bot."
            )

        parse_mode = (
            enums.ParseMode.HTML
            if caption and ("<b>" in caption and "</b>" in caption)
            else enums.ParseMode.DISABLED
        )

        target_ref: Union[int, str] = chat_id
        for attempt in range(3):
            try:
                sent_msg = await bot_client.send_audio(
                    chat_id=target_ref,
                    audio=str(file_path),
                    file_name=file_path.name,
                    title=title,
                    performer=performer,
                    duration=duration or 0,
                    thumb=str(thumb_path) if thumb_path and thumb_path.exists() else None,
                    caption=caption,
                    parse_mode=parse_mode,
                    progress=progress_cb,
                )
                resolved_chat_id = (
                    getattr(getattr(sent_msg, "chat", None), "id", None)
                    or (chat_id if isinstance(chat_id, int) else 0)
                )
                if sent_msg.id > self._known_latest_ids.get(resolved_chat_id, 0):
                    self._known_latest_ids[resolved_chat_id] = sent_msg.id
                return _extract_media_info_from_message(sent_msg, resolved_chat_id, sent_msg.id)
            except FloodWait as fw:
                logger.warning("FloodWait (%ss) while uploading %s", fw.value, file_path.name)
                await asyncio.sleep(fw.value + 1)
            except Exception as exc:
                err_msg = str(exc)
                if attempt == 0 and ("PEER_ID_INVALID" in err_msg or "CHANNEL_INVALID" in err_msg):
                    info = await self._probe_bot_http_get_chat(chat_id)
                    if info.get("username"):
                        target_ref = info["username"]
                        continue
                    if info.get("ok") is True:
                        raise TelegramUnavailableError(
                            f"Bot cannot resolve MTProto peer for {chat_id} yet. "
                            "Forward one message from that channel to your bot or post a message in the channel, then retry."
                        ) from exc
                    raise TelegramUnavailableError(
                        f"Bot cannot post to channel {chat_id}: {info.get('description') or err_msg}. "
                        "Ensure the bot is an Administrator with Post Messages permission."
                    ) from exc
                raise

        raise RuntimeError(f"Failed to upload {file_path.name} after FloodWait retries")
