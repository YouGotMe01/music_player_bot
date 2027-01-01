"""Bounded temporary audio disk cache with LRU eviction, single-flight progressive caching, and prefetching."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import shutil
import time
from typing import Dict, Optional
import uuid

import aiofiles
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import Song
from app.services.auto_playlists import sync_composer_playlists
from app.services.metadata import resolve_metadata
from app.services.telegram_client import (
    TelegramMessageNotFoundError,
    TelegramProvider,
)

logger = logging.getLogger(__name__)


class CacheFullError(RuntimeError):
    """Raised when disk space or configured cache quota cannot fit a file."""


@dataclass
class CacheStats:
    cache_directory: str
    used_bytes: int
    max_bytes: int
    file_count: int
    artwork_bytes: int


@dataclass
class InFlightDownload:
    """Tracks an active single-flight progressive download from Telegram."""

    song_id: int
    part_path: Path
    final_path: Path
    expected_size: int
    bytes_written: int = 0
    ready_to_finalize: bool = False
    part_readers: int = 0
    done: bool = False
    error: Optional[BaseException] = None
    cond: asyncio.Condition = field(default_factory=asyncio.Condition)
    task: Optional[asyncio.Task[Path]] = None


class AudioCacheManager:
    """Manages temporary cached Telegram audio files with bounded LRU eviction."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        telegram: TelegramProvider,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.telegram = telegram
        self.cache_dir = settings.cache_dir_path.resolve()
        self.compat_dir = self.cache_dir / "compat"
        self.artwork_dir = settings.artwork_dir_path.resolve()
        self.max_bytes = settings.cache_max_bytes
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.compat_dir.mkdir(parents=True, exist_ok=True)
        self.artwork_dir.mkdir(parents=True, exist_ok=True)

        self._inflight: Dict[int, InFlightDownload] = {}
        self._inflight_guard = asyncio.Lock()
        self._compat_locks: Dict[int, asyncio.Lock] = {}
        self._active_readers: Dict[Path, int] = {}
        self._evict_lock = asyncio.Lock()

        self._cleanup_stale_parts()

    def _cleanup_stale_parts(self) -> None:
        for directory in (self.cache_dir, self.compat_dir):
            if not directory.exists():
                continue
            for entry in directory.glob("*.part"):
                with suppress(OSError):
                    entry.unlink(missing_ok=True)

    def _audio_cache_files(self) -> list[Path]:
        """Return all completed cached audio files (original + compat MP3, excludes .part)."""
        files = []
        for directory in (self.cache_dir, self.compat_dir):
            if not directory.exists():
                continue
            for p in directory.iterdir():
                if p.is_file() and not p.name.startswith(".") and not p.name.endswith(".part"):
                    files.append(p)
        return files

    def find_cached_path(self, song_id: int) -> Optional[Path]:
        for p in self.cache_dir.glob(f"{song_id}.*"):
            if p.is_file() and not p.name.endswith(".part"):
                if p.stat().st_size > 0:
                    return p
        return None

    @staticmethod
    def _touch_file(path: Path) -> None:
        now = time.time()
        try:
            os.utime(path, (now, now))
        except OSError:
            pass

    @asynccontextmanager
    async def pin_reader(self, path: Path):
        """Pin a cached file while it is actively being streamed so LRU will not unlink it."""
        self._active_readers[path] = self._active_readers.get(path, 0) + 1
        self._touch_file(path)
        try:
            yield
        finally:
            count = self._active_readers.get(path, 1) - 1
            if count <= 0:
                self._active_readers.pop(path, None)
            else:
                self._active_readers[path] = count

    async def get_stats(self) -> CacheStats:
        files = self._audio_cache_files()
        used = 0
        for f in files:
            try:
                used += f.stat().st_size
            except OSError:
                pass

        art_bytes = 0
        if self.artwork_dir.exists():
            for a in self.artwork_dir.iterdir():
                if a.is_file():
                    try:
                        art_bytes += a.stat().st_size
                    except OSError:
                        pass

        return CacheStats(
            cache_directory=str(self.cache_dir),
            used_bytes=used,
            max_bytes=self.max_bytes,
            file_count=len(files),
            artwork_bytes=art_bytes,
        )

    async def clear_cache(self) -> int:
        """Delete all unpinned cached audio files and return number of files removed."""
        removed = 0
        async with self._evict_lock:
            for f in self._audio_cache_files():
                if self._active_readers.get(f, 0) > 0:
                    continue
                try:
                    f.unlink(missing_ok=True)
                    removed += 1
                except OSError as exc:
                    logger.warning("Failed to delete cached file %s: %s", f, exc)
        return removed

    async def evict_if_needed(self, incoming_bytes: int = 0) -> None:
        """Evict least-recently-used cached audio files until usage + incoming <= max_bytes."""
        async with self._evict_lock:
            entries: list[tuple[float, int, Path]] = []
            total = 0
            for f in self._audio_cache_files():
                try:
                    st = f.stat()
                except OSError:
                    continue
                total += st.st_size
                last_used = max(st.st_atime, st.st_mtime)
                entries.append((last_used, st.st_size, f))

            target_limit = max(0, self.max_bytes - max(0, incoming_bytes))
            if total <= target_limit:
                return

            entries.sort(key=lambda item: item[0])
            for _ts, size, path in entries:
                if total <= target_limit:
                    break
                if self._active_readers.get(path, 0) > 0:
                    continue
                try:
                    path.unlink(missing_ok=True)
                    total -= size
                    logger.info("Evicted cached track %s (%d bytes)", path.name, size)
                except OSError as exc:
                    logger.warning("Failed to evict %s: %s", path, exc)

    def _valid_cached_original(self, song: Song) -> Optional[Path]:
        existing = self.find_cached_path(song.id)
        if existing is None:
            return None
        if song.file_size and song.file_size > 0:
            try:
                if existing.stat().st_size < song.file_size:
                    logger.warning(
                        "Discarding truncated cached audio %s (%d/%d bytes)",
                        existing.name,
                        existing.stat().st_size,
                        song.file_size,
                    )
                    existing.unlink(missing_ok=True)
                    return None
            except OSError:
                return None
        return existing

    async def start_or_get_stream_handle(
        self, song: Song
    ) -> tuple[Optional[Path], Optional[InFlightDownload]]:
        """Return either a completed cached Path or an active progressive InFlightDownload."""
        existing = self._valid_cached_original(song)
        if existing is not None:
            self._touch_file(existing)
            return existing, None

        async with self._inflight_guard:
            existing = self._valid_cached_original(song)
            if existing is not None:
                self._touch_file(existing)
                return existing, None

            state = self._inflight.get(song.id)
            if state is None or state.done:
                ext = Path(song.filename).suffix.lower() or ".mp3"
                final_path = self.cache_dir / f"{song.id}{ext}"
                part_path = self.cache_dir / f".{song.id}.{uuid.uuid4().hex}.part"
                state = InFlightDownload(
                    song_id=song.id,
                    part_path=part_path,
                    final_path=final_path,
                    expected_size=song.file_size or 0,
                )
                state.task = asyncio.create_task(self._stream_and_cache_song(song, state))
                self._inflight[song.id] = state
            return None, state

    async def wait_for_offset(self, state: InFlightDownload, needed_bytes: int) -> None:
        """Wait until at least `needed_bytes` have been written or download finishes/errors."""
        async with state.cond:
            while not state.done and state.bytes_written < needed_bytes:
                await state.cond.wait()
            if state.error is not None:
                raise state.error

    async def ensure_cached(self, song: Song) -> Path:
        """Return local path for song, awaiting full download from Telegram if not cached."""
        cached_path, state = await self.start_or_get_stream_handle(song)
        if cached_path is not None:
            return cached_path
        assert state is not None and state.task is not None
        return await state.task

    async def trigger_prefetch(self, song: Song) -> str:
        """Start background caching for `song` if not already cached or downloading."""
        cached_path, state = await self.start_or_get_stream_handle(song)
        if cached_path is not None:
            return "cached"
        assert state is not None
        return "prefetching"

    async def ensure_compat_mp3_cached(self, song: Song) -> Path:
        """Transcode an unplayable track (e.g. FLAC/Opus on iOS/Mini App) into cached 320kbps MP3."""
        compat_path = self.compat_dir / f"{song.id}.mp3"
        if compat_path.exists() and compat_path.stat().st_size > 0:
            self._touch_file(compat_path)
            return compat_path

        lock = self._compat_locks.setdefault(song.id, asyncio.Lock())
        async with lock:
            if compat_path.exists() and compat_path.stat().st_size > 0:
                self._touch_file(compat_path)
                return compat_path

            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                raise RuntimeError("MP3 compatibility transcoding is unavailable (ffmpeg not found).")

            source_path = await self.ensure_cached(song)
            self.compat_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = self.compat_dir / f".{song.id}.{uuid.uuid4().hex}.part"

            try:
                async with self.pin_reader(source_path):
                    proc = await asyncio.create_subprocess_exec(
                        ffmpeg_bin,
                        "-y",
                        "-v",
                        "error",
                        "-i",
                        str(source_path),
                        "-vn",
                        "-map",
                        "0:a:0",
                        "-c:a",
                        "libmp3lame",
                        "-b:a",
                        "320k",
                        "-ar",
                        "44100",
                        "-f",
                        "mp3",
                        str(tmp_path),
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    _stdout, stderr = await proc.communicate()
                if proc.returncode != 0 or not tmp_path.exists() or tmp_path.stat().st_size == 0:
                    err_txt = stderr.decode("utf-8", errors="replace").strip()
                    raise RuntimeError(
                        f"Audio transcoding failed ({proc.returncode}): {err_txt or 'empty output'}"
                    )
                os.replace(tmp_path, compat_path)
                self._touch_file(compat_path)
            except BaseException:
                with suppress(OSError):
                    tmp_path.unlink(missing_ok=True)
                raise

            await self.evict_if_needed(incoming_bytes=0)
            return compat_path

    async def _stream_and_cache_song(self, song: Song, state: InFlightDownload) -> Path:
        try:
            await self.evict_if_needed(incoming_bytes=song.file_size or 0)
            state.part_path.parent.mkdir(parents=True, exist_ok=True)

            async with aiofiles.open(state.part_path, "wb") as fp:
                async for chunk in self.telegram.iter_media_chunks(
                    song.telegram_chat_id, song.telegram_message_id
                ):
                    if not chunk:
                        continue
                    await fp.write(chunk)
                    await fp.flush()
                    async with state.cond:
                        state.bytes_written += len(chunk)
                        state.cond.notify_all()

            if state.bytes_written == 0 or not state.part_path.exists():
                raise RuntimeError("Downloaded audio file is empty")
            if song.file_size and song.file_size > 0 and state.bytes_written < song.file_size:
                raise RuntimeError(
                    f"Incomplete Telegram download ({state.bytes_written}/{song.file_size} bytes)"
                )

            # Wait briefly for any active 64 KB progressive reader to close part_path before rename
            async with state.cond:
                state.ready_to_finalize = True
                while state.part_readers > 0:
                    await state.cond.wait()
                os.replace(state.part_path, state.final_path)
                self._touch_file(state.final_path)

            await self.evict_if_needed(incoming_bytes=0)
            await self._enrich_metadata_from_file(song.id, song.filename, state.final_path)

            async with state.cond:
                state.done = True
                state.cond.notify_all()
            return state.final_path

        except TelegramMessageNotFoundError as exc:
            state.part_path.unlink(missing_ok=True)
            async with self.session_factory() as session:
                db_song = await session.get(Song, song.id)
                if db_song:
                    db_song.is_available = False
                    await session.commit()
            async with state.cond:
                state.error = exc
                state.done = True
                state.cond.notify_all()
            raise
        except OSError as exc:
            logger.exception("Disk error while caching song %s: %s", song.id, exc)
            state.part_path.unlink(missing_ok=True)
            err = CacheFullError(f"Disk error while caching track {song.id}: {exc}")
            async with state.cond:
                state.error = err
                state.done = True
                state.cond.notify_all()
            raise err from exc
        except Exception as exc:
            logger.exception("Failed to cache song %s from Telegram: %s", song.id, exc)
            state.part_path.unlink(missing_ok=True)
            async with state.cond:
                state.error = exc
                state.done = True
                state.cond.notify_all()
            raise
        finally:
            async with self._inflight_guard:
                if self._inflight.get(song.id) is state:
                    self._inflight.pop(song.id, None)

    async def _enrich_metadata_from_file(
        self, song_id: int, filename: str, file_path: Path
    ) -> None:
        try:
            meta = await asyncio.to_thread(
                resolve_metadata,
                filename=filename,
                embedded_file_path=file_path,
            )
            artwork_saved = False
            if meta.artwork_bytes:
                art_path = self.artwork_dir / f"{song_id}.img"
                await asyncio.to_thread(art_path.write_bytes, meta.artwork_bytes)
                artwork_saved = True

            async with self.session_factory() as session:
                db_song = await session.get(Song, song_id)
                if db_song is None:
                    return
                if meta.title and meta.title != "Untitled Track":
                    db_song.title = meta.title
                if meta.artist and meta.artist != "Unknown Artist":
                    db_song.artist = meta.artist
                if meta.album and meta.album != "Unknown Album":
                    db_song.album = meta.album
                composer_updated = False
                if meta.composer and db_song.composer != meta.composer:
                    db_song.composer = meta.composer
                    composer_updated = True
                if meta.duration:
                    db_song.duration = meta.duration
                if meta.audio_codec:
                    db_song.audio_codec = meta.audio_codec
                if artwork_saved:
                    db_song.artwork_reference = f"embedded:{song_id}"
                await session.commit()
                if composer_updated:
                    await sync_composer_playlists(session)
        except Exception as exc:
            logger.debug("Embedded metadata enrichment skipped for song %s: %s", song_id, exc)

    async def get_artwork_path(self, song: Song) -> Optional[Path]:
        """Return cached artwork file path, extracting embedded art or fetching Telegram thumb."""
        local_art = self.artwork_dir / f"{song.id}.img"
        if local_art.exists() and local_art.stat().st_size > 0:
            return local_art

        # If an in-flight download is currently enriching metadata/artwork, wait for it
        in_flight = self._inflight.get(song.id)
        if in_flight is not None and in_flight.task is not None and not in_flight.done:
            try:
                await asyncio.shield(in_flight.task)
            except Exception:
                pass
            if local_art.exists() and local_art.stat().st_size > 0:
                return local_art

        cached_audio = self.find_cached_path(song.id)
        if cached_audio is not None:
            await self._enrich_metadata_from_file(song.id, song.filename, cached_audio)
            if local_art.exists() and local_art.stat().st_size > 0:
                return local_art

        if song.artwork_reference and not song.artwork_reference.startswith("embedded:"):
            fetched = await self.telegram.download_thumbnail(
                song.telegram_chat_id,
                song.telegram_message_id,
                local_art,
            )
            if fetched and fetched.exists():
                return fetched
        return None
