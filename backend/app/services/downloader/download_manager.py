"""WZML-X-inspired task manager, live status formatter, and bot upload pipeline."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timezone
import html
import io
import logging
from pathlib import Path
import re
import shutil
import time
from typing import Callable, Dict, List, Optional, Tuple
import uuid

from mutagen import File as MutagenFile
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import DownloadJob, Playlist, PlaylistItem, Song, utc_now
from app.services.downloader.duplicate_check import find_duplicate_song
from app.services.downloader.masstamilan import (
    MassAlbum,
    MasstamilanScraper,
    safe_extract_zip,
)
from app.services.downloader.spotify_downloader import (
    SpotDLRunner,
    SpotifyPlaylistInfo,
    download_cover_image,
    fetch_spotify_playlist_info,
    is_spotify_playlist_url,
)
from app.services.downloader.web_downloader import WebMusicDownloader
from app.services.indexer import ChannelIndexer
from app.services.metadata import extract_embedded_metadata, resolve_metadata
from app.services.telegram_client import TelegramProvider

logger = logging.getLogger(__name__)


def format_bytes(num_bytes: float) -> str:
    """Format byte count into human-readable units."""
    units = ["B", "KB", "MB", "GB"]
    val = max(0.0, float(num_bytes))
    for unit in units:
        if val < 1024.0 or unit == units[-1]:
            return f"{val:.2f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.2f} GB"


def format_duration(seconds: Optional[float]) -> str:
    """Format seconds into MM:SS or HH:MM:SS."""
    if seconds is None or seconds < 0:
        return "--:--"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def build_progress_bar(pct: float, width: int = 12) -> str:
    """Render a WZML-X style Unicode progress bar."""
    clamped = max(0.0, min(100.0, pct))
    filled = int(round((clamped / 100.0) * width))
    return f"[{'█' * filled}{'░' * (width - filled)}] {clamped:.1f}%"


def _build_temp_thumbnail(
    artwork_bytes: Optional[bytes],
    dest_path: Path,
) -> Optional[Path]:
    """Write a Telegram-compatible (<200 KB, <=320px) temp JPEG thumbnail without touching audio files."""
    if not artwork_bytes:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(artwork_bytes)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((320, 320))
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=85, optimize=True)
            data = buf.getvalue()
            if len(data) > 200 * 1024:
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=68, optimize=True)
                data = buf.getvalue()
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(data)
        return dest_path
    except Exception:
        return None


def _read_first_easy_tag(tags, keys: Tuple[str, ...]) -> Optional[str]:
    if not tags:
        return None
    for key in keys:
        val = tags.get(key)
        if not val:
            continue
        item = val[0] if isinstance(val, (list, tuple)) else val
        cleaned = str(item).strip()
        if cleaned:
            return cleaned
    return None


def extract_audio_quality_details(file_path: Path) -> Dict[str, str]:
    """Read-only extraction of audio format, quality metrics, and extra display tags via mutagen."""
    details: Dict[str, str] = {}
    ext_fmt = file_path.suffix.lstrip(".").upper()
    if ext_fmt:
        details["format"] = ext_fmt

    if not file_path.exists() or file_path.stat().st_size == 0:
        return details

    try:
        raw_audio = MutagenFile(file_path, easy=False)
        easy_audio = MutagenFile(file_path, easy=True)
    except Exception:
        return details

    info = getattr(raw_audio, "info", None) or getattr(easy_audio, "info", None)
    quality_parts: List[str] = []
    if ext_fmt:
        quality_parts.append(ext_fmt)

    if info is not None:
        bits = getattr(info, "bits_per_sample", None)
        if isinstance(bits, int) and bits > 0:
            details["bit_depth"] = f"{bits}-bit"
            quality_parts.append(f"{bits}-bit")

        sample_rate = getattr(info, "sample_rate", None)
        if isinstance(sample_rate, (int, float)) and sample_rate > 0:
            khz = f"{sample_rate / 1000:g} kHz"
            details["sample_rate"] = khz
            quality_parts.append(khz)

        bitrate = getattr(info, "bitrate", None)
        if isinstance(bitrate, (int, float)) and bitrate > 0:
            kbps = int(round(bitrate / 1000))
            if kbps > 0:
                details["bitrate"] = f"{kbps} kbps"
                quality_parts.append(f"{kbps} kbps")

    if quality_parts:
        details["quality"] = " • ".join(quality_parts)

    tags = getattr(easy_audio, "tags", None)
    if tags:
        raw_date = _read_first_easy_tag(tags, ("date", "year", "originaldate"))
        if raw_date:
            yr_m = re.match(r"(\d{4})", raw_date)
            details["year"] = yr_m.group(1) if yr_m else raw_date[:16]
        genre = _read_first_easy_tag(tags, ("genre",))
        if genre:
            details["genre"] = genre
        track = _read_first_easy_tag(tags, ("tracknumber",))
        if track:
            details["track"] = track

    return details


def format_audio_caption(file_path: Path, embedded: dict, resolved) -> str:
    """Build a Telegram HTML caption with metadata labels, values, and audio quality."""
    extra = extract_audio_quality_details(file_path)
    title = str(embedded.get("title") or resolved.title or file_path.stem).strip()
    artist = str(embedded.get("artist") or resolved.artist or "").strip()
    album = str(embedded.get("album") or resolved.album or "").strip()
    composer = str(embedded.get("composer") or resolved.composer or "").strip()
    duration = embedded.get("duration") or resolved.duration

    fields: List[Tuple[str, str]] = []
    if title:
        fields.append(("Title", title))
    if artist and artist.casefold() != "unknown artist":
        fields.append(("Artist", artist))
    if album and album.casefold() != "unknown album":
        fields.append(("Album", album))
    if composer:
        fields.append(("Composer", composer))
    if extra.get("year"):
        fields.append(("Year", extra["year"]))
    if extra.get("genre"):
        fields.append(("Genre", extra["genre"]))
    if extra.get("track"):
        fields.append(("Track", extra["track"]))
    if duration and duration > 0:
        fields.append(("Duration", format_duration(duration)))
    if extra.get("quality"):
        fields.append(("Quality", extra["quality"]))
    elif resolved.audio_codec:
        fields.append(("Quality", str(resolved.audio_codec)))

    try:
        size_bytes = file_path.stat().st_size
        if size_bytes > 0:
            fields.append(("Size", format_bytes(size_bytes)))
    except OSError:
        pass

    lines: List[str] = []
    visible_len = 0
    for label, value in fields:
        clean_val = value.strip()
        if not clean_val:
            continue
        plain_line = f"{label}: {clean_val}"
        addition = len(plain_line) + (1 if lines else 0)
        if visible_len + addition > 1020:
            remaining = 1020 - visible_len - len(label) - 4
            if remaining > 12:
                clipped = clean_val[:remaining].rstrip() + "..."
                lines.append(f"<b>{html.escape(label)}:</b> {html.escape(clipped)}")
            break
        lines.append(f"<b>{html.escape(label)}:</b> {html.escape(clean_val)}")
        visible_len += addition

    return "\n".join(lines)


@dataclass
class DownloadTask:
    """Runtime representation of a download + upload job."""

    gid: str
    user_id: int
    chat_id: int
    source: str  # "spotify" | "masstamilan"
    query_or_url: str
    title: str
    quality: str = "auto"
    force: bool = False
    status: str = "queued"  # queued | running | completed | cancelled | failed
    stage: str = "Queued"
    progress_pct: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bps: float = 0.0
    eta_seconds: Optional[int] = None
    current_track_name: Optional[str] = None
    current_track_idx: int = 0
    total_tracks: int = 0
    uploaded_tracks: int = 0
    skipped_duplicates: int = 0
    failed_tracks: int = 0
    error_message: Optional[str] = None
    created_at: datetime = field(default_factory=utc_now)
    finished_at: Optional[datetime] = None

    # Runtime handles (excluded from serialization)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    active_process: Optional[asyncio.subprocess.Process] = field(default=None, repr=False)
    async_task: Optional[asyncio.Task] = field(default=None, repr=False)
    preloaded_album: Optional[MassAlbum] = field(default=None, repr=False)
    selected_indices: Optional[List[int]] = field(default=None, repr=False)
    _last_bytes: int = field(default=0, repr=False)
    _last_tick: float = field(default_factory=time.monotonic, repr=False)
    _playlist_info: Optional[SpotifyPlaylistInfo] = field(default=None, repr=False)
    _uploaded_refs: List[Tuple[int, int]] = field(default_factory=list, repr=False)
    _existing_song_ids: List[int] = field(default_factory=list, repr=False)
    created_playlist_name: Optional[str] = None
    created_playlist_count: int = 0

    def update_transfer_progress(self, current: int, total: int) -> None:
        now = time.monotonic()
        dt = now - self._last_tick
        if dt >= 0.35 or current == total:
            delta = max(0, current - self._last_bytes)
            if dt > 0:
                inst_speed = delta / dt
                self.speed_bps = (
                    inst_speed if self.speed_bps == 0 else (0.6 * self.speed_bps + 0.4 * inst_speed)
                )
            self._last_bytes = current
            self._last_tick = now

        self.downloaded_bytes = current
        self.total_bytes = total
        if total > 0:
            self.progress_pct = min(100.0, (current / total) * 100.0)
            if self.speed_bps > 0 and current < total:
                self.eta_seconds = int((total - current) / self.speed_bps)
            else:
                self.eta_seconds = 0
        elif self.total_tracks > 0 and self.current_track_idx > 0:
            self.progress_pct = min(100.0, (self.current_track_idx / self.total_tracks) * 100.0)

    def reset_transfer_counters(self) -> None:
        self.downloaded_bytes = 0
        self.total_bytes = 0
        self.speed_bps = 0.0
        self.eta_seconds = None
        self._last_bytes = 0
        self._last_tick = time.monotonic()


class DownloadManager:
    """Manages queued/active music downloads, Telegram bot uploads, and live /status boards."""

    def __init__(
        self,
        settings: Settings,
        session_factory: async_sessionmaker[AsyncSession],
        telegram: TelegramProvider,
        indexer: ChannelIndexer,
        *,
        masstamilan: Optional[MasstamilanScraper] = None,
        spotdl: Optional[SpotDLRunner] = None,
        web_downloader: Optional[WebMusicDownloader] = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.telegram = telegram
        self.indexer = indexer
        self.masstamilan = masstamilan or MasstamilanScraper(base_url=settings.masstamilan_base_url)
        self.spotdl = spotdl or SpotDLRunner(settings)
        self.web_downloader = web_downloader or WebMusicDownloader(settings)

        self._dl_sem = asyncio.Semaphore(settings.download_concurrency)
        self._ul_sem = asyncio.Semaphore(settings.upload_concurrency)
        self._tasks: Dict[str, DownloadTask] = {}
        self._mass_album_cache: Dict[str, Tuple[float, MassAlbum]] = {}
        self._status_messages: Dict[Tuple[int, int], str] = {}  # (chat_id, msg_id) -> last_text
        self._status_loop_task: Optional[asyncio.Task] = None
        self._notify_cb: Optional[Callable[[int, str], asyncio.Future]] = None

    def set_notifier(self, callback: Callable[[int, str], object]) -> None:
        """Set async callback(chat_id, text) used to notify users on task completion."""
        self._notify_cb = callback

    def list_active_tasks(self) -> List[DownloadTask]:
        return [t for t in self._tasks.values() if t.status in ("queued", "running")]

    def list_all_tasks(self) -> List[DownloadTask]:
        return sorted(self._tasks.values(), key=lambda t: t.created_at, reverse=True)

    def cache_mass_album(self, url: str, album: MassAlbum) -> None:
        now = time.monotonic()
        expired = [k for k, (ts, _alb) in self._mass_album_cache.items() if now - ts > 1800]
        for k in expired:
            self._mass_album_cache.pop(k, None)
        while len(self._mass_album_cache) >= 50:
            oldest = next(iter(self._mass_album_cache))
            self._mass_album_cache.pop(oldest, None)
        self._mass_album_cache[url.strip()] = (now, album)

    def get_cached_mass_album(self, url: str) -> Optional[MassAlbum]:
        entry = self._mass_album_cache.get(url.strip())
        if entry is None:
            return None
        ts, album = entry
        if time.monotonic() - ts > 1800:
            self._mass_album_cache.pop(url.strip(), None)
            return None
        return album

    def get_task(self, gid: str) -> Optional[DownloadTask]:
        return self._tasks.get(gid.strip())

    async def get_recent_jobs(self, limit: int = 15) -> List[DownloadJob]:
        async with self.session_factory() as session:
            res = await session.execute(
                select(DownloadJob).order_by(desc(DownloadJob.created_at)).limit(limit)
            )
            return list(res.scalars().all())

    async def enqueue(
        self,
        *,
        user_id: int,
        chat_id: int,
        source: str,
        query_or_url: str,
        title: Optional[str] = None,
        quality: str = "auto",
        force: bool = False,
        preloaded_album: Optional[MassAlbum] = None,
        selected_indices: Optional[List[int]] = None,
    ) -> DownloadTask:
        gid = uuid.uuid4().hex[:8]
        display_title = title or (preloaded_album.title if preloaded_album else query_or_url[:80])
        task = DownloadTask(
            gid=gid,
            user_id=user_id,
            chat_id=chat_id,
            source=source,
            query_or_url=query_or_url.strip(),
            title=display_title,
            quality=quality,
            force=force,
            status="queued",
            stage="Queued",
            preloaded_album=preloaded_album,
            selected_indices=selected_indices,
        )
        self._tasks[gid] = task
        await self._persist_job(task)
        task.async_task = asyncio.create_task(self._run_task(task))
        return task

    async def cancel_task(self, gid: str) -> bool:
        task = self._tasks.get(gid.strip())
        if task is None or task.status not in ("queued", "running"):
            return False

        task.cancel_event.set()
        task.stage = "Cancelling..."
        if task.active_process is not None and task.active_process.returncode is None:
            with suppress(ProcessLookupError):
                task.active_process.terminate()
        if task.async_task is not None and not task.async_task.done():
            task.async_task.cancel()
        return True

    async def cancel_all(self) -> int:
        active = self.list_active_tasks()
        count = 0
        for task in active:
            if await self.cancel_task(task.gid):
                count += 1
        return count

    async def shutdown(self) -> None:
        """Cancel all active tasks and stop background status updater cleanly."""
        if self._status_loop_task is not None:
            self._status_loop_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._status_loop_task
            self._status_loop_task = None

        for task in self.list_active_tasks():
            await self.cancel_task(task.gid)
            if task.async_task is not None:
                with suppress(asyncio.CancelledError, Exception):
                    await task.async_task

    async def _persist_job(self, task: DownloadTask) -> None:
        async with self.session_factory() as session:
            job = await session.scalar(select(DownloadJob).where(DownloadJob.gid == task.gid))
            if job is None:
                job = DownloadJob(
                    gid=task.gid,
                    user_id=task.user_id,
                    chat_id=task.chat_id,
                    source=task.source,
                    query_or_url=task.query_or_url,
                    title=task.title,
                    quality=task.quality,
                    status=task.status,
                    total_tracks=task.total_tracks,
                    uploaded_tracks=task.uploaded_tracks,
                    skipped_duplicates=task.skipped_duplicates,
                    failed_tracks=task.failed_tracks,
                    error_message=task.error_message,
                    created_at=task.created_at,
                    finished_at=task.finished_at,
                )
                session.add(job)
            else:
                job.title = task.title
                job.status = task.status
                job.total_tracks = task.total_tracks
                job.uploaded_tracks = task.uploaded_tracks
                job.skipped_duplicates = task.skipped_duplicates
                job.failed_tracks = task.failed_tracks
                job.error_message = task.error_message
                job.finished_at = task.finished_at
            await session.commit()

    def register_status_message(self, chat_id: int, message_id: int, initial_text: str) -> None:
        # Track only the latest auto-updating status board per chat to avoid redundant edits/FloodWait
        for existing_key in [k for k in self._status_messages if k[0] == chat_id and k[1] != message_id]:
            self._status_messages.pop(existing_key, None)
        self._status_messages[(chat_id, message_id)] = initial_text
        if self._status_loop_task is None or self._status_loop_task.done():
            self._status_loop_task = asyncio.create_task(self._status_refresh_loop())

    def unregister_status_message(self, chat_id: int, message_id: int) -> None:
        """Stop auto-updating a closed status board message."""
        self._status_messages.pop((chat_id, message_id), None)

    def format_status_board(self) -> str:
        active = self.list_active_tasks()
        if not active:
            return "✅ **No active downloads or uploads.**\nUse `/dl`, `/spotify`, `/mass`, or `/search` to queue music."

        running_cnt = sum(1 for t in active if t.status == "running")
        queued_cnt = sum(1 for t in active if t.status == "queued")
        lines = [f"⚡ **Active Tasks** ({running_cnt} running, {queued_cnt} queued)\n"]

        for idx, task in enumerate(active[:8], start=1):
            src_label = {
                "spotify": "Spotify",
                "masstamilan": "Masstamilan",
                "web": "YouTube Music",
            }.get(task.source, task.source.title())
            track_info = f" ({task.current_track_idx}/{task.total_tracks})" if task.total_tracks else ""
            current = f" • `{task.current_track_name}`" if task.current_track_name else ""

            if task.total_bytes > 0:
                pct = task.progress_pct
                size_line = (
                    f"{format_bytes(task.downloaded_bytes)} / {format_bytes(task.total_bytes)} "
                    f"• {format_bytes(task.speed_bps)}/s • ETA {format_duration(task.eta_seconds)}"
                )
            elif task.total_tracks > 0:
                pct = (task.current_track_idx / task.total_tracks) * 100.0
                size_line = (
                    f"Uploaded: {task.uploaded_tracks} | Skipped: {task.skipped_duplicates} "
                    f"| Failed: {task.failed_tracks}"
                )
            else:
                pct = task.progress_pct
                size_line = "Preparing..."

            lines.append(
                f"**{idx}. {task.title}** [{src_label}]\n"
                f"├ **Stage:** {task.stage}{track_info}{current}\n"
                f"├ `{build_progress_bar(pct)}`\n"
                f"├ {size_line}\n"
                f"└ **GID:** `{task.gid}` | `/cancel {task.gid}`"
            )

        if len(active) > 8:
            lines.append(f"\n_...and {len(active) - 8} more queued tasks._")
        return "\n".join(lines)

    def build_status_markup(self):
        from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        active = self.list_active_tasks()
        if not active:
            return None

        rows = []
        cancel_row = []
        for t in active[:4]:
            cancel_row.append(InlineKeyboardButton(f"❌ {t.gid}", callback_data=f"dl:cancel:{t.gid}"))
            if len(cancel_row) == 2:
                rows.append(cancel_row)
                cancel_row = []
        if cancel_row:
            rows.append(cancel_row)

        rows.append(
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="dl:refresh"),
                InlineKeyboardButton("🛑 Cancel All", callback_data="dl:cancelall"),
            ]
        )
        rows.append([InlineKeyboardButton("✖ Close", callback_data="dl:close")])
        return InlineKeyboardMarkup(rows)

    async def _status_refresh_loop(self) -> None:
        from pyrogram.errors import FloodWait, MessageIdInvalid, MessageNotModified

        interval = self.settings.status_update_interval_seconds
        while self._status_messages:
            await asyncio.sleep(interval)
            bot = self.telegram.get_bot_client()
            if bot is None:
                break

            text = self.format_status_board()
            markup = self.build_status_markup()
            active_exists = bool(self.list_active_tasks())

            stale_keys = []
            for (chat_id, msg_id), prev_text in list(self._status_messages.items()):
                if text == prev_text and active_exists:
                    continue
                try:
                    await bot.edit_message_text(
                        chat_id=chat_id,
                        message_id=msg_id,
                        text=text,
                        reply_markup=markup,
                        disable_web_page_preview=True,
                    )
                    self._status_messages[(chat_id, msg_id)] = text
                except MessageNotModified:
                    self._status_messages[(chat_id, msg_id)] = text
                except MessageIdInvalid:
                    stale_keys.append((chat_id, msg_id))
                except FloodWait as fw:
                    await asyncio.sleep(fw.value + 1)
                except Exception as exc:
                    logger.debug("Status edit failed for %s/%s: %s", chat_id, msg_id, exc)
                    stale_keys.append((chat_id, msg_id))

            for k in stale_keys:
                self._status_messages.pop(k, None)

            if not active_exists:
                self._status_messages.clear()
                break

    async def _run_task(self, task: DownloadTask) -> None:
        staging_dir = (self.settings.downloads_dir_path / task.gid).resolve()
        try:
            async with self._dl_sem:
                if task.cancel_event.is_set():
                    raise asyncio.CancelledError("Task cancelled while queued")

                task.status = "running"
                task.stage = "Fetching Info"
                await self._persist_job(task)

                if task.source == "masstamilan":
                    await self._execute_masstamilan(task, staging_dir)
                elif task.source == "web":
                    await self._execute_web(task, staging_dir)
                else:
                    await self._execute_spotify(task, staging_dir)

                if task.uploaded_tracks > 0:
                    task.stage = "Indexing"
                    await self.indexer.sync_all(full_rescan=False, wait=True)

                if task._playlist_info is not None and (task._uploaded_refs or task._existing_song_ids):
                    task.stage = "Creating Playlist"
                    await self._sync_spotify_playlist(task)

                task.status = "completed"
                task.stage = "Completed"
                task.progress_pct = 100.0
                task.finished_at = utc_now()
                await self._persist_job(task)
                await self._send_completion_notice(task)

        except asyncio.CancelledError:
            task.status = "cancelled"
            task.stage = "Cancelled"
            task.finished_at = utc_now()
            await self._persist_job(task)
            await self._send_completion_notice(task)
        except Exception as exc:
            logger.exception("Download task %s failed: %s", task.gid, exc)
            task.status = "failed"
            task.stage = "Failed"
            task.error_message = str(exc)
            task.finished_at = utc_now()
            await self._persist_job(task)
            await self._send_completion_notice(task)
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

    async def _execute_masstamilan(self, task: DownloadTask, staging_dir: Path) -> None:
        album = task.preloaded_album or await self.masstamilan.fetch_album(task.query_or_url)
        task.title = album.title or task.title

        # ZIP path when explicitly requested or when only ZIP URLs exist
        use_zip = task.quality in ("zip", "zip128") or (
            not album.tracks and bool(album.pick_zip_url())
        )
        if use_zip:
            zip_url = album.pick_zip_url("128" if task.quality in ("128", "zip128") else "320")
            if not zip_url:
                raise RuntimeError("No downloadable tracks or ZIP archive found on this Masstamilan page.")

            task.stage = "Downloading ZIP"
            task.reset_transfer_counters()
            zip_path = await self.masstamilan.download_file(
                zip_url,
                staging_dir,
                progress_cb=task.update_transfer_progress,
                cancel_event=task.cancel_event,
            )

            task.stage = "Extracting"
            extract_dir = staging_dir / "extracted"
            audio_files = safe_extract_zip(zip_path, extract_dir)
            zip_path.unlink(missing_ok=True)
            if not audio_files:
                raise RuntimeError("ZIP archive contained no supported audio files.")

            task.total_tracks = len(audio_files)
            for idx, audio_path in enumerate(audio_files, start=1):
                if task.cancel_event.is_set():
                    raise asyncio.CancelledError()
                task.current_track_idx = idx
                task.current_track_name = audio_path.name
                await self._check_and_upload_file(task, audio_path)
            return

        tracks = album.tracks
        if task.selected_indices:
            tracks = [tracks[i] for i in task.selected_indices if 0 <= i < len(tracks)]
        if not tracks:
            raise RuntimeError("No downloadable tracks found on this Masstamilan page.")

        q_pref = "128" if task.quality == "128" else "320"
        task.total_tracks = len(tracks)

        for idx, track in enumerate(tracks, start=1):
            if task.cancel_event.is_set():
                raise asyncio.CancelledError()

            task.current_track_idx = idx
            task.current_track_name = track.title

            # Pre-download duplicate check against SQLite library
            if not task.force:
                async with self.session_factory() as session:
                    dup = await find_duplicate_song(
                        session,
                        title=track.title,
                        artist=track.singers,
                        album=album.title,
                    )
                    if dup is not None:
                        task.skipped_duplicates += 1
                        continue

            dl_url = track.pick_url(q_pref)
            if not dl_url:
                task.failed_tracks += 1
                continue

            task.stage = "Downloading"
            task.reset_transfer_counters()
            try:
                file_path = await self.masstamilan.download_file(
                    dl_url,
                    staging_dir,
                    progress_cb=task.update_transfer_progress,
                    cancel_event=task.cancel_event,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Failed downloading %s: %s", track.title, exc)
                task.failed_tracks += 1
                continue

            await self._check_and_upload_file(task, file_path)

    async def _execute_web(self, task: DownloadTask, staging_dir: Path) -> None:
        task.stage = "Downloading (YouTube Music)"

        def on_line(line: str) -> None:
            if "[download]" in line or "[ExtractAudio]" in line:
                task.current_track_name = line[:70]

        def on_proc(proc: Optional[asyncio.subprocess.Process]) -> None:
            task.active_process = proc

        files = await self.web_downloader.download(
            task.query_or_url,
            staging_dir,
            quality=task.quality,
            on_line=on_line,
            on_process=on_proc,
            cancel_event=task.cancel_event,
        )
        task.total_tracks = len(files)

        for idx, audio_path in enumerate(files, start=1):
            if task.cancel_event.is_set():
                raise asyncio.CancelledError()
            task.current_track_idx = idx
            task.current_track_name = audio_path.name
            await self._check_and_upload_file(task, audio_path)

    async def _execute_spotify(self, task: DownloadTask, staging_dir: Path) -> None:
        if is_spotify_playlist_url(task.query_or_url):
            task.stage = "Fetching Playlist Info"
            info = await fetch_spotify_playlist_info(task.query_or_url)
            if info is not None:
                task._playlist_info = info
                task.title = info.name
                await self._persist_job(task)

        task.stage = "Downloading (spotDL)"

        def on_line(line: str) -> None:
            if (
                "downloaded" in line.lower()
                or "downloading" in line.lower()
                or "retrying" in line.lower()
            ):
                task.current_track_name = line[:70]

        def on_proc(proc: Optional[asyncio.subprocess.Process]) -> None:
            task.active_process = proc

        partial_errors: List[str] = []
        files = await self.spotdl.download(
            task.query_or_url,
            staging_dir,
            quality=task.quality,
            on_line=on_line,
            on_process=on_proc,
            on_errors=partial_errors.extend,
            cancel_event=task.cancel_event,
        )
        task.failed_tracks += len(partial_errors)
        if partial_errors and not task.error_message:
            task.error_message = partial_errors[0][:300]
        task.total_tracks = len(files) + len(partial_errors)

        for idx, audio_path in enumerate(files, start=1):
            if task.cancel_event.is_set():
                raise asyncio.CancelledError()
            task.current_track_idx = idx
            task.current_track_name = audio_path.name
            await self._check_and_upload_file(task, audio_path)

    async def _check_and_upload_file(self, task: DownloadTask, audio_path: Path) -> None:
        """Read-only metadata inspection, duplicate check, and bot upload without altering audio_path."""
        embedded = extract_embedded_metadata(audio_path)
        resolved = resolve_metadata(filename=audio_path.name, embedded_file_path=audio_path)

        if not task.force:
            task.stage = "Checking Duplicates"
            async with self.session_factory() as session:
                dup = await find_duplicate_song(
                    session,
                    title=resolved.title,
                    artist=resolved.artist,
                    album=resolved.album,
                    duration=resolved.duration,
                )
                if dup is not None:
                    task.skipped_duplicates += 1
                    task._existing_song_ids.append(dup.id)
                    audio_path.unlink(missing_ok=True)
                    return

        target_channel = self.settings.parsed_upload_channel_id
        if target_channel is None:
            raise RuntimeError("No UPLOAD_CHANNEL_ID or TELEGRAM_CHANNEL_IDS configured.")

        caption = format_audio_caption(audio_path, embedded, resolved)
        thumb_path = _build_temp_thumbnail(
            embedded.get("artwork_bytes"),
            audio_path.parent / f".thumb_{uuid.uuid4().hex[:6]}.jpg",
        )
        try:
            async with self._ul_sem:
                if task.cancel_event.is_set():
                    raise asyncio.CancelledError()
                task.stage = "Uploading"
                task.reset_transfer_counters()
                uploaded_info = await self.telegram.upload_audio(
                    target_channel,
                    audio_path,
                    title=embedded.get("title") or resolved.title,
                    performer=embedded.get("artist") or resolved.artist,
                    duration=embedded.get("duration") or resolved.duration,
                    thumb_path=thumb_path,
                    caption=caption,
                    progress_cb=task.update_transfer_progress,
                )
                task.uploaded_tracks += 1
                if uploaded_info is not None and uploaded_info.chat_id and uploaded_info.message_id:
                    task._uploaded_refs.append((uploaded_info.chat_id, uploaded_info.message_id))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Upload failed for %s: %s", audio_path.name, exc)
            task.failed_tracks += 1
            if task.uploaded_tracks == 0 and task.total_tracks <= 1:
                raise
        finally:
            if thumb_path is not None:
                thumb_path.unlink(missing_ok=True)
            audio_path.unlink(missing_ok=True)

    async def _sync_spotify_playlist(self, task: DownloadTask) -> None:
        """Create or update an editable app playlist with the Spotify playlist's name and cover image."""
        info = task._playlist_info
        if info is None:
            return

        cover_result: Optional[Tuple[bytes, str]] = None
        if info.cover_url:
            cover_result = await download_cover_image(info.cover_url)

        async with self.session_factory() as session:
            # Preserve track ordering across both newly indexed uploads and pre-existing duplicates
            song_ids: List[int] = []
            seen_ids: set[int] = set()

            if task._uploaded_refs:
                msg_ids = [mid for _cid, mid in task._uploaded_refs]
                rows = (
                    await session.execute(
                        select(Song.id, Song.telegram_chat_id, Song.telegram_message_id).where(
                            Song.telegram_message_id.in_(msg_ids)
                        )
                    )
                ).all()
                by_ref = {(cid, mid): sid for sid, cid, mid in rows}
                for ref in task._uploaded_refs:
                    sid = by_ref.get(ref)
                    if sid is not None and sid not in seen_ids:
                        song_ids.append(sid)
                        seen_ids.add(sid)

            for sid in task._existing_song_ids:
                if sid not in seen_ids:
                    song_ids.append(sid)
                    seen_ids.add(sid)

            if not song_ids:
                return

            playlist_name = info.name.strip()[:200]
            playlist = await session.scalar(
                select(Playlist).where(
                    Playlist.auto_key.is_(None),
                    func.lower(Playlist.name) == playlist_name.lower(),
                )
            )
            if playlist is None:
                playlist = Playlist(
                    name=playlist_name,
                    description=(info.description or "Imported from Spotify")[:1000],
                )
                session.add(playlist)
                await session.flush()

            if cover_result is not None:
                cover_bytes, ext = cover_result
                covers_dir = self.settings.artwork_dir_path / "playlists"
                covers_dir.mkdir(parents=True, exist_ok=True)
                cover_name = f"playlist_{playlist.id}{ext}"
                cover_path = covers_dir / cover_name
                try:
                    cover_path.write_bytes(cover_bytes)
                    playlist.cover_image_filename = cover_name
                except OSError as exc:
                    logger.warning("Could not write playlist cover %s: %s", cover_path, exc)

            existing_items = set(
                (
                    await session.execute(
                        select(PlaylistItem.song_id).where(PlaylistItem.playlist_id == playlist.id)
                    )
                ).scalars().all()
            )
            max_pos = await session.scalar(
                select(func.coalesce(func.max(PlaylistItem.position), -1)).where(
                    PlaylistItem.playlist_id == playlist.id
                )
            )
            pos = int(max_pos) + 1
            for sid in song_ids:
                if sid not in existing_items:
                    session.add(
                        PlaylistItem(
                            playlist_id=playlist.id,
                            song_id=sid,
                            position=pos,
                        )
                    )
                    existing_items.add(sid)
                    pos += 1

            playlist.updated_at = utc_now()
            await session.commit()
            task.created_playlist_name = playlist.name
            task.created_playlist_count = len(existing_items)

    async def _send_completion_notice(self, task: DownloadTask) -> None:
        if self._notify_cb is None or not task.chat_id:
            return
        if task.status == "completed":
            pl_line = (
                f"\nPlaylist: **{task.created_playlist_name}** ({task.created_playlist_count} tracks)"
                if task.created_playlist_name
                else ""
            )
            err_line = (
                f"\nSample error: `{task.error_message[:250]}`"
                if task.failed_tracks > 0 and task.error_message
                else ""
            )
            msg = (
                f"✅ **Completed:** `{task.title}` (`{task.gid}`)\n"
                f"Uploaded: **{task.uploaded_tracks}** | "
                f"Skipped duplicates: **{task.skipped_duplicates}** | "
                f"Failed: **{task.failed_tracks}**"
                f"{pl_line}{err_line}"
            )
        elif task.status == "cancelled":
            msg = (
                f"🛑 **Cancelled:** `{task.title}` (`{task.gid}`)\n"
                f"Uploaded before cancel: **{task.uploaded_tracks}**"
            )
        else:
            msg = (
                f"❌ **Failed:** `{task.title}` (`{task.gid}`)\n"
                f"Error: `{task.error_message or 'Unknown error'}`"
            )
        with suppress(Exception):
            res = self._notify_cb(task.chat_id, msg)
            if asyncio.iscoroutine(res):
                await res
