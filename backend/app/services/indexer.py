"""Telegram channel indexing service with incremental sync, deduplication, and deletion tracking."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import Setting, Song
from app.services.auto_playlists import sync_composer_playlists
from app.services.metadata import (
    _norm_compare,
    is_supported_audio,
    parse_caption_fields,
    resolve_metadata,
)
from app.services.telegram_client import TelegramMediaInfo, TelegramProvider, TelegramUnavailableError

logger = logging.getLogger(__name__)


@dataclass
class SyncProgress:
    """Live synchronization progress & summary."""

    is_running: bool = False
    mode: str = "idle"
    current_channel: Optional[str] = None
    processed_messages: int = 0
    total_messages: int = 0
    added: int = 0
    updated: int = 0
    duplicates_skipped: int = 0
    non_audio_skipped: int = 0
    deleted_marked: int = 0
    errors: int = 0
    last_error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None

    def to_dict(self) -> Dict:
        return asdict(self)


class ChannelIndexer:
    """Indexes audio tracks from configured Telegram channels into SQLite."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        telegram: TelegramProvider,
        on_composers_synced: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.telegram = telegram
        self._on_composers_synced = on_composers_synced
        self._sync_lock = asyncio.Lock()
        self.progress = SyncProgress()

    async def _get_setting(self, session: AsyncSession, key: str) -> Optional[str]:
        row = await session.get(Setting, key)
        return row.value if row else None

    async def _set_setting(self, session: AsyncSession, key: str, value: str) -> None:
        row = await session.get(Setting, key)
        if row is None:
            session.add(Setting(key=key, value=value))
        else:
            row.value = value

    async def get_last_sync_info(self) -> Dict[str, Optional[str]]:
        async with self.session_factory() as session:
            return {
                "last_sync_at": await self._get_setting(session, "last_sync_at"),
                "last_sync_status": await self._get_setting(session, "last_sync_status"),
            }

    async def sync_all(self, full_rescan: bool = False, wait: bool = False) -> SyncProgress:
        """Synchronize all configured channels. Prevents overlapping runs unless wait=True."""
        if not wait and self._sync_lock.locked():
            return self.progress

        async with self._sync_lock:
            self.progress = SyncProgress(
                is_running=True,
                mode="full" if full_rescan else "incremental",
                started_at=datetime.now(timezone.utc).isoformat(),
            )

            channels = self.settings.parsed_channel_ids
            if not channels:
                self.progress.is_running = False
                self.progress.last_error = "No TELEGRAM_CHANNEL_IDS configured."
                self.progress.finished_at = datetime.now(timezone.utc).isoformat()
                return self.progress

            status_msg = "interrupted"
            try:
                for channel_ref in channels:
                    await self._sync_single_channel(channel_ref, full_rescan=full_rescan)
                status_msg = "completed" if self.progress.errors == 0 else "completed_with_errors"
            except asyncio.CancelledError:
                status_msg = "cancelled"
                raise
            except TelegramUnavailableError as exc:
                self.progress.errors += 1
                self.progress.last_error = str(exc)
                status_msg = "failed"
            except Exception as exc:
                logger.exception("Unexpected error during channel sync: %s", exc)
                self.progress.errors += 1
                self.progress.last_error = str(exc)
                status_msg = "failed"
            finally:
                self.progress.is_running = False
                self.progress.current_channel = None
                self.progress.finished_at = datetime.now(timezone.utc).isoformat()

                async with self.session_factory() as session:
                    await sync_composer_playlists(
                        session,
                        artwork_dir=self.settings.artwork_dir_path.resolve(),
                    )
                    await self._set_setting(session, "last_sync_at", self.progress.finished_at)
                    await self._set_setting(session, "last_sync_status", status_msg)
                    await session.commit()

                if self._on_composers_synced is not None:
                    try:
                        self._on_composers_synced()
                    except Exception as exc:
                        logger.debug("Composer cover backfill hook failed: %s", exc)

            return self.progress

    async def _sync_single_channel(self, channel_ref, full_rescan: bool) -> None:
        info = await self.telegram.get_chat_info(channel_ref)
        if not info.accessible:
            self.progress.errors += 1
            self.progress.last_error = f"Cannot access channel {channel_ref}: {info.error}"
            logger.warning(self.progress.last_error)
            return

        chat_id = info.chat_id
        self.progress.current_channel = info.title
        state_key = f"sync_last_msg_id:{chat_id}"

        async with self.session_factory() as session:
            last_saved_raw = await self._get_setting(session, state_key)
            last_saved_id = int(last_saved_raw) if last_saved_raw and last_saved_raw.isdigit() else 0

        latest_id = await self.telegram.get_latest_message_id(chat_id)
        if latest_id <= 0:
            logger.info("Channel %s (%s) is empty.", info.title, chat_id)
            return

        start_id = 1 if full_rescan else max(1, last_saved_id + 1)

        if start_id <= latest_id:
            self.progress.total_messages += latest_id - start_id + 1
            highest_seen = last_saved_id

            async for media_info in self.telegram.iter_messages_range(chat_id, start_id, latest_id):
                self.progress.processed_messages += 1
                highest_seen = max(highest_seen, media_info.message_id)
                await self._process_message(chat_id, media_info)

                if self.progress.processed_messages % 50 == 0:
                    async with self.session_factory() as session:
                        await self._set_setting(session, state_key, str(highest_seen))
                        await session.commit()

            async with self.session_factory() as session:
                await self._set_setting(session, state_key, str(highest_seen))
                await session.commit()

        # On full rescan (or if start_id > latest_id), verify existing indexed messages for deletion
        if full_rescan:
            await self._verify_existing_messages(chat_id)

    async def _verify_existing_messages(self, chat_id: int) -> None:
        """Check previously indexed songs in batches to mark deleted Telegram messages unavailable."""
        async with self.session_factory() as session:
            res = await session.execute(
                select(Song.id, Song.telegram_message_id)
                .where(Song.telegram_chat_id == chat_id, Song.is_available.is_(True))
                .order_by(Song.telegram_message_id)
            )
            rows = res.all()

        if not rows:
            return

        # Re-fetch in contiguous chunks or individual spans using iter_messages_range
        msg_to_song_ids: Dict[int, List[int]] = {}
        for song_id, mid in rows:
            msg_to_song_ids.setdefault(mid, []).append(song_id)

        sorted_mids = sorted(msg_to_song_ids.keys())
        if not sorted_mids:
            return

        # Group nearby message IDs into windows <= 200 to minimize API calls
        windows: List[tuple[int, int]] = []
        w_start = sorted_mids[0]
        w_end = sorted_mids[0]
        for mid in sorted_mids[1:]:
            if mid - w_start < 200:
                w_end = mid
            else:
                windows.append((w_start, w_end))
                w_start = mid
                w_end = mid
        windows.append((w_start, w_end))

        deleted_song_ids: List[int] = []
        for w_start, w_end in windows:
            async for media_info in self.telegram.iter_messages_range(chat_id, w_start, w_end):
                if media_info.message_id in msg_to_song_ids:
                    if media_info.is_empty or not media_info.file_id:
                        deleted_song_ids.extend(msg_to_song_ids[media_info.message_id])

        if deleted_song_ids:
            async with self.session_factory() as session:
                res = await session.execute(select(Song).where(Song.id.in_(deleted_song_ids)))
                for song in res.scalars():
                    if song.is_available:
                        song.is_available = False
                        self.progress.deleted_marked += 1
                await session.commit()

    async def _process_message(self, chat_id: int, media_info: TelegramMediaInfo) -> None:
        async with self.session_factory() as session:
            # Handle deleted / empty message
            if media_info.is_empty or not media_info.file_id:
                existing = await session.scalar(
                    select(Song).where(
                        Song.telegram_chat_id == chat_id,
                        Song.telegram_message_id == media_info.message_id,
                    )
                )
                if existing and existing.is_available:
                    existing.is_available = False
                    self.progress.deleted_marked += 1
                    await session.commit()
                return

            if not is_supported_audio(
                filename=media_info.file_name,
                mime_type=media_info.mime_type,
                is_telegram_audio=media_info.is_audio,
            ):
                self.progress.non_audio_skipped += 1
                return

            filename = media_info.file_name or f"track_{chat_id}_{media_info.message_id}.mp3"
            meta = resolve_metadata(
                filename=filename,
                telegram_title=media_info.title,
                telegram_performer=media_info.performer,
                telegram_caption=media_info.caption,
                telegram_duration=media_info.duration,
                telegram_mime_type=media_info.mime_type,
                embedded_file_path=None,
            )

            # Check if this exact message already exists
            existing_msg = await session.scalar(
                select(Song).where(
                    Song.telegram_chat_id == chat_id,
                    Song.telegram_message_id == media_info.message_id,
                )
            )
            if existing_msg is not None:
                existing_msg.telegram_file_id = media_info.file_id
                existing_msg.telegram_file_unique_id = media_info.file_unique_id
                existing_msg.is_available = True
                cap_fields = parse_caption_fields(media_info.caption)
                cur_title_norm = _norm_compare(existing_msg.title)
                meta_title_norm = _norm_compare(meta.title)
                title_looks_wrong = (
                    not cur_title_norm
                    or existing_msg.title == "Untitled Track"
                    or (
                        meta_title_norm
                        and meta_title_norm != cur_title_norm
                        and cur_title_norm
                        in {
                            _norm_compare(existing_msg.composer),
                            _norm_compare(meta.composer),
                            _norm_compare(existing_msg.artist),
                        }
                    )
                )
                if meta.title and meta.title != "Untitled Track" and (
                    cap_fields.get("title") or title_looks_wrong
                ):
                    existing_msg.title = meta.title
                if meta.artist and meta.artist != "Unknown Artist" and (
                    cap_fields.get("artist") or title_looks_wrong
                ):
                    existing_msg.artist = meta.artist
                if meta.duration and not existing_msg.duration:
                    existing_msg.duration = meta.duration
                if meta.composer and not existing_msg.composer:
                    existing_msg.composer = meta.composer
                if meta.album and meta.album != "Unknown Album" and (
                    cap_fields.get("album") or existing_msg.album == "Unknown Album"
                ):
                    existing_msg.album = meta.album
                if media_info.has_thumb and not existing_msg.artwork_reference:
                    existing_msg.artwork_reference = media_info.thumb_file_id
                self.progress.updated += 1
                await session.commit()
                return

            # Duplicate detection across active tracks using telegram_file_unique_id
            if media_info.file_unique_id:
                dup = await session.scalar(
                    select(Song).where(
                        Song.telegram_file_unique_id == media_info.file_unique_id,
                        Song.is_available.is_(True),
                    )
                )
                if dup is not None:
                    self.progress.duplicates_skipped += 1
                    return

            song = Song(
                telegram_chat_id=chat_id,
                telegram_message_id=media_info.message_id,
                telegram_file_id=media_info.file_id,
                telegram_file_unique_id=media_info.file_unique_id,
                filename=filename,
                title=meta.title,
                artist=meta.artist,
                album=meta.album,
                composer=meta.composer,
                duration=meta.duration,
                file_size=media_info.file_size,
                mime_type=meta.mime_type,
                audio_codec=meta.audio_codec,
                artwork_reference=media_info.thumb_file_id if media_info.has_thumb else None,
                is_available=True,
            )
            session.add(song)
            await session.commit()
            self.progress.added += 1

    async def mark_song_unavailable(self, song_id: int) -> None:
        """Mark a song unavailable when Telegram reports its message deleted."""
        async with self.session_factory() as session:
            song = await session.get(Song, song_id)
            if song and song.is_available:
                song.is_available = False
                await session.commit()
