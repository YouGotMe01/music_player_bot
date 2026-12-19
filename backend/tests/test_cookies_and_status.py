"""Tests for Netscape cookies.txt handling, runner cookie args, /cookies bot command, and live status on enqueue."""

from __future__ import annotations

import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List

import pytest

from app.config import Settings
from app.services.downloader.bot_handlers import register_downloader_handlers
from app.services.downloader.cookies import (
    MAX_COOKIES_FILE_BYTES,
    append_cookie_hint,
    clear_uploaded_cookies,
    get_cookies_status,
    prepare_cookies_copy,
    save_cookies_file,
    validate_netscape_cookies,
)
from app.services.downloader.download_manager import DownloadManager
from app.services.downloader.spotify_downloader import SpotDLRunner
from app.services.downloader.web_downloader import WebMusicDownloader
from app.services.indexer import ChannelIndexer
from tests.conftest import MockChannel, MockTelegramProvider

_SAMPLE_COOKIES = (
    "\ufeff# Netscape HTTP Cookie File\r\n"
    ".youtube.com\tTRUE\t/\tTRUE\t1900000000\tSID\tsecret_yt_token_123\r\n"
    "#HttpOnly_.google.com\tTRUE\t/\tTRUE\t1900000000\tHSID\tsecret_google_456\r\n"
    ".example.com\tFALSE\t/\tFALSE\t1900000000\tPREF\tabc\r\n"
).encode("utf-8")


def test_validate_save_copy_and_clear_cookies(test_settings: Settings, tmp_path: Path):
    normalized, total, yt_count = validate_netscape_cookies(_SAMPLE_COOKIES)
    assert "\r" not in normalized
    assert not normalized.startswith("\ufeff")
    assert "#HttpOnly_.google.com" in normalized
    assert total == 3
    assert yt_count == 2

    with pytest.raises(ValueError, match="empty"):
        validate_netscape_cookies(b"   ")
    with pytest.raises(ValueError, match="2 MB"):
        validate_netscape_cookies(b"a" * (MAX_COOKIES_FILE_BYTES + 1))
    with pytest.raises(ValueError, match="No valid Netscape cookie"):
        validate_netscape_cookies(b"hello world not cookies")

    saved_path, saved_total, saved_yt = save_cookies_file(test_settings, _SAMPLE_COOKIES)
    assert saved_path == test_settings.cookies_dir_path / "cookies.txt"
    assert saved_total == 3
    assert saved_yt == 2
    assert test_settings.resolved_cookies_file == saved_path

    status = get_cookies_status(test_settings)
    assert status is not None
    assert status.source_label == "Uploaded via /cookies"
    assert status.total_cookies == 3
    assert status.youtube_cookies == 2

    # Per-task copy is normalized and independent of master file
    copy_path = prepare_cookies_copy(test_settings, tmp_path / "stage")
    assert copy_path is not None
    assert copy_path.exists()
    assert copy_path != saved_path
    assert "secret_yt_token_123" in copy_path.read_text(encoding="utf-8")

    # Explicit YTDLP_COOKIES_FILE overrides uploaded cache
    explicit_file = tmp_path / "override_cookies.txt"
    explicit_file.write_bytes(_SAMPLE_COOKIES)
    override_settings = test_settings.model_copy(update={"ytdlp_cookies_file": str(explicit_file)})
    assert override_settings.resolved_cookies_file == explicit_file
    assert get_cookies_status(override_settings).source_label == "YTDLP_COOKIES_FILE"

    assert clear_uploaded_cookies(test_settings) is True
    assert clear_uploaded_cookies(test_settings) is False


def test_runner_cookie_flags_and_hints(test_settings: Settings, tmp_path: Path):
    cookie_file = tmp_path / ".cookies.txt"
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")

    sp_cmd = SpotDLRunner(test_settings).build_command(
        "https://open.spotify.com/track/abc", "320", cookies_path=cookie_file
    )
    assert "--cookie-file" in sp_cmd
    assert str(cookie_file) in sp_cmd

    yt_cmd = WebMusicDownloader(test_settings).build_command(
        "https://music.youtube.com/watch?v=123", tmp_path, "flac", cookies_path=cookie_file
    )
    assert "--cookies" in yt_cmd
    assert str(cookie_file) in yt_cmd

    bot_err = "ERROR: [youtube] YOVIX3lKixo: Sign in to confirm you're not a bot."
    assert "Upload your YouTube cookies.txt" in append_cookie_hint(bot_err, used_cookies=False)
    assert "expired or revoked" in append_cookie_hint(bot_err, used_cookies=True)


class _FakeMessage:
    def __init__(
        self,
        text: str = "",
        *,
        chat_id: int = 101,
        chat_type: str = "ChatType.PRIVATE",
        user_id: int = 101,
        msg_id: int = 1,
        document=None,
        reply_to_message=None,
    ) -> None:
        self.text = text
        self.caption = None
        self.id = msg_id
        self.chat = SimpleNamespace(id=chat_id, type=chat_type)
        self.from_user = SimpleNamespace(id=user_id)
        self.document = document
        self.reply_to_message = reply_to_message
        self.replies: List[SimpleNamespace] = []
        self.edits: List[SimpleNamespace] = []
        self.deleted = False

    async def delete(self):
        self.deleted = True

    async def reply_text(self, text: str, reply_markup=None, disable_web_page_preview=False):
        sent = _FakeMessage(
            text=text,
            chat_id=self.chat.id,
            chat_type=self.chat.type,
            user_id=self.from_user.id,
            msg_id=self.id + 100 + len(self.replies),
        )
        sent.reply_markup = reply_markup
        self.replies.append(sent)
        return sent

    async def edit_text(self, text: str, reply_markup=None, disable_web_page_preview=False):
        self.text = text
        self.reply_markup = reply_markup
        self.edits.append(SimpleNamespace(text=text, reply_markup=reply_markup))
        return self


class _FakeBotClient:
    def __init__(self, doc_bytes: bytes = b"") -> None:
        self.commands: Dict[str, object] = {}
        self.callback_handler = None
        self.doc_bytes = doc_bytes

    def on_message(self, flt):
        cmd_names = list(getattr(flt, "commands", []) or [])

        def decorator(fn):
            for name in cmd_names:
                self.commands[name] = fn
            return fn

        return decorator

    def on_callback_query(self):
        def decorator(fn):
            self.callback_handler = fn
            return fn

        return decorator

    async def download_media(self, _msg, in_memory: bool = False):
        if in_memory:
            return BytesIO(self.doc_bytes)
        raise NotImplementedError


class _SlowDummyRunner:
    async def download(self, *_args, cancel_event=None, **_kwargs):
        for _ in range(40):
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError()
            await asyncio.sleep(0.05)
        return []


async def test_enqueue_shows_live_status_and_cookies_commands(
    test_settings: Settings, db_session_factory
):
    settings = test_settings.model_copy(update={"admin_user_id": 101})
    tg = MockTelegramProvider()
    tg.add_channel(MockChannel(chat_id=-1001001, title="Music Dump"))

    registrar = {}
    tg.set_bot_registrar = lambda cb: registrar.setdefault("cb", cb)  # type: ignore[attr-defined]
    tg.get_bot_client = lambda: None  # type: ignore[attr-defined]

    indexer = ChannelIndexer(settings, db_session_factory, tg)
    mgr = DownloadManager(
        settings,
        db_session_factory,
        tg,
        indexer,
        spotdl=_SlowDummyRunner(),  # type: ignore[arg-type]
        web_downloader=_SlowDummyRunner(),  # type: ignore[arg-type]
    )
    register_downloader_handlers(tg, mgr, settings)

    fake_bot = _FakeBotClient(doc_bytes=_SAMPLE_COOKIES)
    registrar["cb"](fake_bot)

    try:
        # 1. Adding a Spotify task shows live status board (not "Task Queued") and registers it
        sp_msg = _FakeMessage("/spotify https://open.spotify.com/track/abc123", msg_id=1)
        await fake_bot.commands["spotify"](fake_bot, sp_msg)
        assert len(sp_msg.replies) == 1
        first_reply = sp_msg.replies[0]
        assert "Task Queued" not in first_reply.text
        assert "Active Tasks" in first_reply.text
        assert "GID:" in first_reply.text
        assert first_reply.reply_markup is not None
        assert (first_reply.chat.id, first_reply.id) in mgr._status_messages

        # 2. Adding a YouTube task via /dl also shows live status with both tasks and tracks only latest status msg
        yt_msg = _FakeMessage("/dl https://music.youtube.com/watch?v=YOVIX3lKixo", msg_id=2)
        await fake_bot.commands["dl"](fake_bot, yt_msg)
        second_reply = yt_msg.replies[0]
        assert "Task Queued" not in second_reply.text
        assert "Active Tasks" in second_reply.text
        assert "2." in second_reply.text
        assert list(mgr._status_messages.keys()) == [(second_reply.chat.id, second_reply.id)]

        # 2b. Active status board includes Close button; clicking it hides message without cancelling tasks
        btn_callbacks = [
            btn.callback_data
            for row in second_reply.reply_markup.inline_keyboard
            for btn in row
        ]
        assert "dl:close" in btn_callbacks
        answered: List[str] = []

        async def _answer(text: str = "", show_alert: bool = False):
            answered.append(text)

        cq = SimpleNamespace(
            data="dl:close",
            from_user=SimpleNamespace(id=101),
            message=second_reply,
            answer=_answer,
        )
        await fake_bot.callback_handler(fake_bot, cq)
        assert second_reply.deleted is True
        assert (second_reply.chat.id, second_reply.id) not in mgr._status_messages
        assert len(mgr.list_active_tasks()) == 2
        assert answered == ["Closed"]

        # 3. /cookies rejected in group chat
        grp_msg = _FakeMessage("/cookies", chat_id=-10099, chat_type="ChatType.SUPERGROUP", msg_id=3)
        await fake_bot.commands["cookies"](fake_bot, grp_msg)
        assert "private chat" in grp_msg.replies[0].text.lower()

        # 4. /cookies upload in private chat saves and reports counts without leaking secret values
        doc_msg = _FakeMessage(
            "/cookies",
            msg_id=4,
            document=SimpleNamespace(file_size=len(_SAMPLE_COOKIES), file_name="cookies.txt"),
        )
        await fake_bot.commands["cookies"](fake_bot, doc_msg)
        saved_reply = doc_msg.replies[0].text
        assert "Saved `cookies.txt`" in saved_reply
        assert "Total cookies: **3**" in saved_reply
        assert "YouTube/Google cookies: **2**" in saved_reply
        assert "secret_yt_token_123" not in saved_reply

        # 5. /cookies without document shows metadata only
        info_msg = _FakeMessage("/cookies", msg_id=5)
        await fake_bot.commands["cookies"](fake_bot, info_msg)
        assert "Uploaded via /cookies" in info_msg.replies[0].text
        assert "secret_yt_token_123" not in info_msg.replies[0].text

        # 6. /clearcookies removes uploaded cookies.txt
        clr_msg = _FakeMessage("/clearcookies", msg_id=6)
        await fake_bot.commands["clearcookies"](fake_bot, clr_msg)
        assert "Removed uploaded `cookies.txt`" in clr_msg.replies[0].text
        assert settings.resolved_cookies_file is None
    finally:
        await mgr.shutdown()
