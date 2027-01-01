"""Web & YouTube Music search and download service (Cloudflare-free fallback for Masstamilan/web)."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import re
import shutil
import sys
from typing import Any, Callable, Dict, List, Optional

from app.config import Settings
from app.services.downloader.cookies import append_cookie_hint, prepare_cookies_copy
from app.services.downloader.spotify_downloader import (
    build_subprocess_env,
    collect_audio_files,
    resolve_isolated_python,
)

logger = logging.getLogger(__name__)

_YOUTUBE_URL_RE = re.compile(
    r"^https?://(?:www\.|music\.|m\.)?(?:youtube\.com|youtu\.be)/",
    re.IGNORECASE,
)


class WebDownloadError(RuntimeError):
    """Raised when YouTube Music / Web search or download fails."""


@dataclass
class WebSearchResult:
    """Single album or song match returned from YouTube Music."""

    title: str
    kind: str  # "album" | "song"
    target: str  # browseId (for album) or watch URL (for song)
    artist: str = ""
    year: Optional[str] = None
    thumbnail_url: Optional[str] = None

    @property
    def subtitle(self) -> str:
        parts = []
        if self.kind == "album":
            parts.append("Album")
        if self.year:
            parts.append(self.year)
        if self.artist:
            parts.append(self.artist)
        return " • ".join(parts)


@dataclass
class WebAlbum:
    """Resolved YouTube Music album ready to download via playlist URL."""

    title: str
    playlist_url: str
    artist: str = ""
    year: Optional[str] = None
    track_count: int = 0
    thumbnail_url: Optional[str] = None
    tracks: List[Dict[str, Any]] = field(default_factory=list)


def is_youtube_url(text: str) -> bool:
    """Return True if text is a YouTube or YouTube Music URL."""
    return bool(_YOUTUBE_URL_RE.match(text.strip()))


def extract_masstamilan_query(url: str) -> str:
    """Derive a clean search query from a Masstamilan album URL slug."""
    path = url.rstrip("/").rsplit("/", 1)[-1]
    cleaned = re.sub(r"-(?:mp3-)?songs?(?:-download)?$", "", path, flags=re.IGNORECASE)
    cleaned = cleaned.replace("-", " ").replace("_", " ").strip()
    return cleaned or url


class WebMusicDownloader:
    """Searches YouTube Music via ytmusicapi and downloads audio via yt-dlp."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def _python_exe() -> str:
        py = resolve_isolated_python()
        return str(py) if py is not None else sys.executable

    @staticmethod
    def _ytdlp_prefix() -> List[str]:
        py = resolve_isolated_python()
        if py is not None:
            return [str(py), "-m", "yt_dlp"]
        which_yt = shutil.which("yt-dlp")
        if which_yt:
            return [which_yt]
        return [sys.executable, "-m", "yt_dlp"]

    async def search(self, query: str, limit: int = 8) -> List[WebSearchResult]:
        """Search YouTube Music for matching albums and songs."""
        q = query.strip()
        if not q:
            return []

        script = """
import json, sys
from ytmusicapi import YTMusic

def pick_thumb(item):
    thumbs = item.get("thumbnails") or []
    return thumbs[-1].get("url") if thumbs and isinstance(thumbs[-1], dict) else None

yt = YTMusic()
q = sys.argv[1]
lim = int(sys.argv[2])
albums = (yt.search(q, filter="albums", limit=max(1, lim // 2)) or [])[: max(1, lim // 2)]
songs = (yt.search(q, filter="songs", limit=max(1, lim - len(albums))) or [])[: max(1, lim - len(albums))]
out = []
for a in albums:
    bid = a.get("browseId")
    if bid:
        out.append({
            "title": a.get("title", ""),
            "kind": "album",
            "target": bid,
            "artist": ", ".join(x.get("name", "") for x in a.get("artists", []) if x.get("name")),
            "year": str(a.get("year")) if a.get("year") else None,
            "thumbnail_url": pick_thumb(a),
        })
for s in songs:
    vid = s.get("videoId")
    if vid:
        out.append({
            "title": s.get("title", ""),
            "kind": "song",
            "target": f"https://music.youtube.com/watch?v={vid}",
            "artist": ", ".join(x.get("name", "") for x in s.get("artists", []) if x.get("name")),
            "year": None,
            "thumbnail_url": pick_thumb(s),
        })
print(json.dumps(out[:lim]))
""".strip()
        proc = await asyncio.create_subprocess_exec(
            self._python_exe(),
            "-c",
            script,
            q,
            str(limit),
            env=build_subprocess_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            raise WebDownloadError(f"YouTube Music search failed: {err or proc.returncode}")

        raw_items = json.loads(stdout.decode("utf-8", errors="replace") or "[]")
        return [
            WebSearchResult(
                title=item["title"],
                kind=item["kind"],
                target=item["target"],
                artist=item.get("artist") or "",
                year=item.get("year"),
                thumbnail_url=item.get("thumbnail_url"),
            )
            for item in raw_items
            if item.get("title") and item.get("target")
        ]

    async def fetch_album(self, browse_id: str) -> WebAlbum:
        """Resolve a YouTube Music album browseId into its playable playlist URL and metadata."""
        script = """
import json, sys
from ytmusicapi import YTMusic

alb = YTMusic().get_album(sys.argv[1])
pid = alb.get("audioPlaylistId") or ""
artists = ", ".join(x.get("name", "") for x in alb.get("artists", []) if x.get("name"))
thumbs = alb.get("thumbnails") or []
thumb_url = thumbs[-1].get("url") if thumbs and isinstance(thumbs[-1], dict) else None
tracks_out = []
for t in (alb.get("tracks") or []):
    vid = t.get("videoId")
    tracks_out.append({
        "title": t.get("title") or "Track",
        "singers": ", ".join(x.get("name", "") for x in (t.get("artists") or []) if x.get("name")) or artists,
        "duration_text": str(t.get("duration") or ""),
        "target_url": f"https://music.youtube.com/watch?v={vid}" if vid else None,
    })
print(json.dumps({
    "title": alb.get("title", "Album"),
    "playlist_url": f"https://music.youtube.com/playlist?list={pid}" if pid else "",
    "artist": artists,
    "year": str(alb.get("year")) if alb.get("year") else None,
    "track_count": len(alb.get("tracks") or []),
    "thumbnail_url": thumb_url,
    "tracks": tracks_out,
}))
""".strip()
        proc = await asyncio.create_subprocess_exec(
            self._python_exe(),
            "-c",
            script,
            browse_id,
            env=build_subprocess_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            raise WebDownloadError(f"Failed to fetch album details: {err or proc.returncode}")

        data = json.loads(stdout.decode("utf-8", errors="replace") or "{}")
        if not data.get("playlist_url"):
            raise WebDownloadError("Album has no playable playlist ID on YouTube Music.")
        return WebAlbum(
            title=data["title"],
            playlist_url=data["playlist_url"],
            artist=data.get("artist") or "",
            year=data.get("year"),
            track_count=int(data.get("track_count") or 0),
            thumbnail_url=data.get("thumbnail_url"),
            tracks=list(data.get("tracks") or []),
        )

    def build_command(
        self,
        url: str,
        staging_dir: Path,
        audio_format: str,
        *,
        cookies_path: Optional[Path] = None,
    ) -> List[str]:
        """Construct yt-dlp CLI arguments preserving metadata and cover artwork."""
        if audio_format == "flac":
            fmt_args = ["--audio-format", "flac"]
        elif audio_format == "128":
            fmt_args = ["--audio-format", "mp3", "--audio-quality", "128K"]
        else:
            fmt_args = ["--audio-format", "mp3", "--audio-quality", "0"]

        cmd = [
            *self._ytdlp_prefix(),
            url.strip(),
            "--extract-audio",
            *fmt_args,
            "--embed-metadata",
            "--embed-thumbnail",
            "--convert-thumbnails",
            "jpg",
            "--yes-playlist",
            "--ignore-errors",
            "--sleep-requests",
            "1",
            "--sleep-interval",
            "2",
            "--max-sleep-interval",
            "5",
            "--newline",
            "-o",
            str(staging_dir / "%(artist,uploader)s - %(title)s.%(ext)s"),
        ]
        if cookies_path is not None:
            cmd.extend(["--cookies", str(cookies_path)])
        return cmd

    async def download(
        self,
        url_or_query: str,
        staging_dir: Path,
        *,
        quality: str = "auto",
        on_line: Optional[Callable[[str], None]] = None,
        on_process: Optional[Callable[[Optional[asyncio.subprocess.Process]], None]] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> List[Path]:
        """Download a YouTube / YouTube Music URL (or search query) into staging_dir."""
        staging_dir.mkdir(parents=True, exist_ok=True)
        target = url_or_query.strip()
        if not is_youtube_url(target):
            target = f"ytsearch1:{target}"

        prefer = self.settings.download_prefer_format.strip().lower()
        if quality in ("flac", "mp3", "320", "128"):
            target_fmt = quality
        else:
            target_fmt = "flac" if prefer == "flac" else "320"

        try:
            return await self._run_once(
                target,
                staging_dir,
                target_fmt,
                on_line=on_line,
                on_process=on_process,
                cancel_event=cancel_event,
            )
        except WebDownloadError:
            if quality == "auto" and target_fmt == "flac" and not collect_audio_files(staging_dir):
                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError("Download cancelled by user")
                logger.warning("yt-dlp FLAC extraction failed; falling back to MP3.")
                return await self._run_once(
                    target,
                    staging_dir,
                    "320",
                    on_line=on_line,
                    on_process=on_process,
                    cancel_event=cancel_event,
                )
            raise

    async def _run_once(
        self,
        target: str,
        staging_dir: Path,
        audio_format: str,
        *,
        on_line: Optional[Callable[[str], None]],
        on_process: Optional[Callable[[Optional[asyncio.subprocess.Process]], None]],
        cancel_event: Optional[asyncio.Event],
    ) -> List[Path]:
        cookies_path = prepare_cookies_copy(self.settings, staging_dir)
        cmd = self.build_command(target, staging_dir, audio_format, cookies_path=cookies_path)
        logger.info("Executing yt-dlp in %s (cookies=%s)", staging_dir, bool(cookies_path))

        error_lines: List[str] = []
        recent_lines: List[str] = []
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                cwd=str(staging_dir),
                env=build_subprocess_env(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            if on_process:
                on_process(proc)

            try:
                assert proc.stdout is not None
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        await self._terminate_process(proc)
                        raise asyncio.CancelledError("Download cancelled by user")
                    try:
                        raw = await asyncio.wait_for(proc.stdout.readline(), timeout=0.5)
                    except asyncio.TimeoutError:
                        if proc.returncode is not None:
                            break
                        continue
                    if not raw:
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if line:
                        recent_lines.append(line)
                        if len(recent_lines) > 25:
                            recent_lines.pop(0)
                        if "ERROR:" in line:
                            error_lines.append(line)
                            if len(error_lines) > 5:
                                error_lines.pop(0)
                        if on_line:
                            on_line(line)
                returncode = await proc.wait()
            finally:
                if on_process:
                    on_process(None)
        finally:
            if cookies_path is not None:
                cookies_path.unlink(missing_ok=True)

        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError("Download cancelled by user")

        files = collect_audio_files(staging_dir)
        if not files:
            reason = "\n".join(error_lines or recent_lines[-5:]) or f"exit code {returncode}"
            raise WebDownloadError(
                append_cookie_hint(
                    f"Web download failed: {reason}",
                    used_cookies=(cookies_path is not None),
                )
            )
        return files

    @staticmethod
    async def _terminate_process(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        with suppress(ProcessLookupError):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except asyncio.TimeoutError:
            with suppress(ProcessLookupError):
                proc.kill()
            with suppress(Exception):
                await proc.wait()
