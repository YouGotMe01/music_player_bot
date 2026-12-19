"""Shared pytest fixtures and mock Telegram provider."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator, Callable, Dict, List, Optional, Union

from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1
import pytest

from app.config import Settings
from app.database import create_engine_and_sessionmaker, init_db
from app.security import hash_password
from app.services.telegram_client import (
    TelegramChannelInfo,
    TelegramMediaInfo,
    TelegramMessageNotFoundError,
    TelegramStatus,
    TelegramUnavailableError,
)


def make_mp3_bytes(
    title: str = "Test Song",
    artist: str = "Test Artist",
    album: str = "Test Album",
    frames: int = 8,
    cover_bytes: Optional[bytes] = None,
    tmp_dir: Optional[Path] = None,
) -> bytes:
    """Generate valid MPEG1 Layer3 bytes with optional ID3v2 tags."""
    frame = b"\xff\xfb\x90\x00" + b"\xab" * 413  # 417 bytes per valid frame
    raw = frame * frames
    if tmp_dir is None:
        return raw
    p = tmp_dir / "gen_tmp.mp3"
    p.write_bytes(raw)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TALB(encoding=3, text=album))
    if cover_bytes:
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover_bytes))
    tags.save(p)
    data = p.read_bytes()
    p.unlink(missing_ok=True)
    return data


@dataclass
class MockChannel:
    chat_id: int
    title: str
    username: Optional[str] = None
    accessible: bool = True
    error: Optional[str] = None
    messages: Dict[int, TelegramMediaInfo] = field(default_factory=dict)
    payloads: Dict[int, bytes] = field(default_factory=dict)
    thumbs: Dict[int, bytes] = field(default_factory=dict)


class MockTelegramProvider:
    """In-memory mock of TelegramProvider for deterministic unit and integration tests."""

    def __init__(self) -> None:
        self.connected = True
        self.configured = True
        self.channels: Dict[Union[int, str], MockChannel] = {}
        self.download_calls: Dict[tuple[int, int], int] = {}
        self.fail_on_iter: Optional[Exception] = None
        self.fail_on_download: Optional[Exception] = None
        self.download_delay_seconds: float = 0.0

    def add_channel(self, channel: MockChannel) -> None:
        self.channels[channel.chat_id] = channel
        if channel.username:
            self.channels[channel.username] = channel

    async def start(self) -> None:
        self.connected = True

    async def stop(self) -> None:
        self.connected = False

    async def get_status(self, channel_ids: List[Union[int, str]]) -> TelegramStatus:
        ch_infos = [await self.get_chat_info(c) for c in channel_ids]
        return TelegramStatus(
            configured=self.configured,
            connected=self.connected,
            mode="user",
            account_name="Mock User",
            username="mockuser",
            channels=ch_infos,
        )

    async def get_chat_info(self, chat_ref: Union[int, str]) -> TelegramChannelInfo:
        if not self.connected:
            raise TelegramUnavailableError("Mock Telegram disconnected")
        ch = self.channels.get(chat_ref)
        if ch is None:
            return TelegramChannelInfo(
                chat_id=chat_ref if isinstance(chat_ref, int) else 0,
                title=str(chat_ref),
                accessible=False,
                error="Channel not found",
            )
        return TelegramChannelInfo(
            chat_id=ch.chat_id,
            title=ch.title,
            username=ch.username,
            accessible=ch.accessible,
            error=ch.error,
        )

    async def get_latest_message_id(self, chat_id: int) -> int:
        if not self.connected:
            raise TelegramUnavailableError("Mock Telegram disconnected")
        ch = self.channels.get(chat_id)
        if not ch or not ch.messages:
            return 0
        return max(ch.messages.keys())

    async def iter_messages_range(
        self, chat_id: int, start_id: int, end_id: int, batch_size: int = 200
    ) -> AsyncIterator[TelegramMediaInfo]:
        if not self.connected:
            raise TelegramUnavailableError("Mock Telegram disconnected")
        if self.fail_on_iter:
            raise self.fail_on_iter
        ch = self.channels.get(chat_id)
        for mid in range(start_id, end_id + 1):
            if ch and mid in ch.messages:
                yield ch.messages[mid]
            else:
                yield TelegramMediaInfo(message_id=mid, chat_id=chat_id, is_empty=True)

    async def get_message_media(self, chat_id: int, message_id: int) -> TelegramMediaInfo:
        if not self.connected:
            raise TelegramUnavailableError("Mock Telegram disconnected")
        ch = self.channels.get(chat_id)
        info = ch.messages.get(message_id) if ch else None
        if info is None or info.is_empty or not info.file_id:
            raise TelegramMessageNotFoundError(f"Message {message_id} deleted")
        return info

    async def download_media(
        self,
        chat_id: int,
        message_id: int,
        dest_path: Path,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Path:
        import asyncio

        if not self.connected:
            raise TelegramUnavailableError("Mock Telegram disconnected")
        if self.download_delay_seconds > 0:
            await asyncio.sleep(self.download_delay_seconds)
        if self.fail_on_download:
            raise self.fail_on_download

        self.download_calls[(chat_id, message_id)] = (
            self.download_calls.get((chat_id, message_id), 0) + 1
        )
        ch = self.channels.get(chat_id)
        info = ch.messages.get(message_id) if ch else None
        if info is None or info.is_empty or message_id not in ch.payloads:
            raise TelegramMessageNotFoundError(f"Message {message_id} deleted")

        data = ch.payloads[message_id]
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        if progress_cb:
            progress_cb(len(data), len(data))
        return dest_path

    async def iter_media_chunks(
        self, chat_id: int, message_id: int, chunk_size: int = 16384
    ) -> AsyncIterator[bytes]:
        import asyncio

        if not self.connected:
            raise TelegramUnavailableError("Mock Telegram disconnected")
        if self.download_delay_seconds > 0:
            await asyncio.sleep(self.download_delay_seconds)
        if self.fail_on_download:
            raise self.fail_on_download

        self.download_calls[(chat_id, message_id)] = (
            self.download_calls.get((chat_id, message_id), 0) + 1
        )
        ch = self.channels.get(chat_id)
        info = ch.messages.get(message_id) if ch else None
        if info is None or info.is_empty or message_id not in ch.payloads:
            raise TelegramMessageNotFoundError(f"Message {message_id} deleted")

        data = ch.payloads[message_id]
        for offset in range(0, len(data), chunk_size):
            yield data[offset : offset + chunk_size]
            await asyncio.sleep(0)

    async def download_thumbnail(
        self, chat_id: int, message_id: int, dest_path: Path
    ) -> Optional[Path]:
        ch = self.channels.get(chat_id)
        if not ch or message_id not in ch.thumbs:
            return None
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(ch.thumbs[message_id])
        return dest_path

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
        if not self.connected:
            raise TelegramUnavailableError("Mock Telegram disconnected")
        ch = self.channels.get(chat_id)
        if ch is None:
            raise TelegramUnavailableError(f"Channel {chat_id} not found")
        payload = file_path.read_bytes()
        if progress_cb:
            progress_cb(len(payload), len(payload))
        next_mid = (max(ch.messages.keys()) + 1) if ch.messages else 1
        uid = f"mock_uid_{ch.chat_id}_{next_mid}_{len(payload)}"
        info = TelegramMediaInfo(
            message_id=next_mid,
            chat_id=ch.chat_id,
            is_empty=False,
            is_audio=True,
            file_id=f"mock_fid_{ch.chat_id}_{next_mid}",
            file_unique_id=uid,
            file_name=file_path.name,
            title=title,
            performer=performer,
            caption=caption,
            duration=duration,
            file_size=len(payload),
            mime_type="audio/flac" if file_path.suffix.lower() == ".flac" else "audio/mpeg",
            has_thumb=bool(thumb_path and thumb_path.exists()),
            thumb_file_id=f"mock_thumb_{next_mid}" if thumb_path and thumb_path.exists() else None,
        )
        ch.messages[next_mid] = info
        ch.payloads[next_mid] = payload
        if thumb_path and thumb_path.exists():
            ch.thumbs[next_mid] = thumb_path.read_bytes()
        return info


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_secret_key="test-secret-key-for-unit-tests-only",
        app_username="testuser",
        app_password_hash=hash_password("secret123"),
        database_url=f"sqlite:///{tmp_path / 'music.db'}",
        cache_directory=str(tmp_path / "cache"),
        cache_max_size_gb=0.001,  # ~1 MB for easy cache tests
        telegram_channel_ids="-1001001",
        cookie_secure=False,
        sync_interval_minutes=0,
    )


@pytest.fixture
async def db_session_factory(test_settings: Settings):
    engine, factory = create_engine_and_sessionmaker(test_settings.async_database_url)
    await init_db(engine)
    yield factory
    await engine.dispose()
