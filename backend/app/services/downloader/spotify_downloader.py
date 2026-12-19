"""Spotify track/album/playlist downloader powered by spotDL + yt-dlp."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Callable, Dict, List, Optional, Sequence, Tuple, Union

import httpx

from app.config import Settings
from app.services.downloader.cookies import append_cookie_hint, prepare_cookies_copy
from app.services.metadata import SUPPORTED_AUDIO_EXTENSIONS

logger = logging.getLogger(__name__)

_SPOTIFY_URL_RE = re.compile(
    r"^(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?(?:track|album|playlist|artist)/[A-Za-z0-9]+|spotify:(?:track|album|playlist|artist):[A-Za-z0-9]+)",
    re.IGNORECASE,
)
_SPOTIFY_CANONICAL_RE = re.compile(
    r"^(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist|artist)/([A-Za-z0-9]+)|spotify:(track|album|playlist|artist):([A-Za-z0-9]+))",
    re.IGNORECASE,
)
_SPOTIFY_TRACK_URL_RE = re.compile(
    r"https?://open\.spotify\.com/(?:intl-[a-z-]+/)?track/[A-Za-z0-9]+",
    re.IGNORECASE,
)
_SPOTIFY_PLAYLIST_RE = re.compile(
    r"^(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?playlist/([A-Za-z0-9]+)|spotify:playlist:([A-Za-z0-9]+))",
    re.IGNORECASE,
)
_RETRY_BATCH_SIZE = 20
_MAX_COVER_BYTES = 5 * 1024 * 1024  # 5 MiB


@dataclass
class SpotifyPlaylistInfo:
    """Public Spotify playlist metadata fetched via Spotify oEmbed."""

    playlist_id: str
    name: str
    cover_url: Optional[str] = None
    description: str = ""


class SpotDLError(RuntimeError):
    """Raised when spotDL fails to download tracks."""


def is_spotify_url(text: str) -> bool:
    """Return True if text is a Spotify track/album/playlist/artist URL or URI."""
    return bool(_SPOTIFY_URL_RE.match(text.strip()))


def canonicalize_spotify_url(text: str) -> str:
    """Strip tracking query parameters from Spotify URLs, leaving search queries intact."""
    stripped = text.strip()
    match = _SPOTIFY_CANONICAL_RE.match(stripped)
    if not match:
        return stripped
    kind = (match.group(1) or match.group(3)).lower()
    item_id = match.group(2) or match.group(4)
    return f"https://open.spotify.com/{kind}/{item_id}"


def extract_spotify_playlist_id(text: str) -> Optional[str]:
    """Extract the playlist ID from a Spotify playlist URL or URI, if applicable."""
    match = _SPOTIFY_PLAYLIST_RE.match(text.strip())
    if not match:
        return None
    return match.group(1) or match.group(2)


def is_spotify_playlist_url(text: str) -> bool:
    """Return True if text points to a Spotify playlist."""
    return extract_spotify_playlist_id(text) is not None


async def fetch_spotify_playlist_info(
    url: str,
    *,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> Optional[SpotifyPlaylistInfo]:
    """Fetch public Spotify playlist name and cover URL using Spotify's oEmbed endpoint."""
    playlist_id = extract_spotify_playlist_id(url)
    if not playlist_id:
        return None

    canonical_url = f"https://open.spotify.com/playlist/{playlist_id}"
    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=True,
            transport=transport,
        ) as client:
            resp = await client.get(
                "https://open.spotify.com/oembed",
                params={"url": canonical_url},
            )
            if resp.status_code != 200:
                logger.warning("Spotify oEmbed returned HTTP %s for playlist %s", resp.status_code, playlist_id)
                return None
            data = resp.json()
    except Exception as exc:
        logger.warning("Failed to fetch Spotify playlist metadata for %s: %s", playlist_id, exc)
        return None

    title = str(data.get("title") or "").strip()
    if not title:
        return None
    cover_url = str(data.get("thumbnail_url") or "").strip() or None
    return SpotifyPlaylistInfo(
        playlist_id=playlist_id,
        name=title,
        cover_url=cover_url,
        description="Imported from Spotify",
    )


def _detect_image_ext(data: bytes) -> Optional[str]:
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


async def download_cover_image(
    cover_url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> Optional[Tuple[bytes, str]]:
    """Download a cover image and return (bytes, extension) after magic-byte validation."""
    if not cover_url.startswith(("http://", "https://")):
        return None
    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            follow_redirects=True,
            headers=headers,
            transport=transport,
        ) as client:
            resp = await client.get(cover_url)
            if resp.status_code != 200:
                return None
            data = resp.content
    except Exception as exc:
        logger.warning("Failed to download playlist cover from %s: %s", cover_url, exc)
        return None

    if not data or len(data) > _MAX_COVER_BYTES:
        return None
    ext = _detect_image_ext(data)
    if ext is None:
        return None
    return data, ext


def collect_audio_files(directory: Path) -> List[Path]:
    """Return all supported audio files inside directory, sorted deterministically."""
    if not directory.exists():
        return []
    files = [
        p
        for p in directory.rglob("*")
        if p.is_file() and p.suffix.lower() in SUPPORTED_AUDIO_EXTENSIONS
    ]
    return sorted(files, key=lambda p: p.name.lower())


def build_subprocess_env() -> Dict[str, str]:
    """Return environment with ~/.spotdl prepended to PATH and unwrapped UTF-8 output."""
    env = os.environ.copy()
    spotdl_home = Path.home() / ".spotdl"
    if spotdl_home.exists():
        cur_path = env.get("PATH", "")
        env["PATH"] = f"{spotdl_home}{os.pathsep}{cur_path}" if cur_path else str(spotdl_home)
    env["COLUMNS"] = "500"
    env["NO_COLOR"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    return env


_SAVED_ERRORS_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{2}-\d{2}-\d{2}$")
_YTDLP_ERR_URL_RE = re.compile(r"YT-DLP download error\s*-\s*(https?://\S+)", re.IGNORECASE)
_DEFAULT_AUDIO_PROVIDERS = ["youtube-music", "youtube", "soundcloud"]
_FALLBACK_AUDIO_PROVIDERS = ["soundcloud", "youtube"]
_RATE_LIMIT_MARKERS = ("rate-limited", "rate limit", "try again later")
_SPOTDL_YTDLP_SLEEP_ARGS = "--sleep-requests 1 --sleep-interval 2 --max-sleep-interval 5"


def _is_youtube_rate_limited(text: str) -> bool:
    lowered = (text or "").lower()
    return any(marker in lowered for marker in _RATE_LIMIT_MARKERS)


def _read_saved_errors(errors_path: Path, limit: Optional[int] = None) -> List[str]:
    """Read unwrapped error lines written by spotDL `--save-errors`."""
    if not errors_path.exists():
        return []
    try:
        raw_lines = errors_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    lines = [
        ln.strip()
        for ln in raw_lines
        if ln.strip() and not _SAVED_ERRORS_TS_RE.match(ln.strip())
    ]
    return lines[-limit:] if limit is not None else lines


def _extract_failed_spotify_urls(lines: Sequence[str]) -> List[str]:
    """Extract unique canonical Spotify track URLs from spotDL error lines."""
    seen: set[str] = set()
    urls: List[str] = []
    for line in lines:
        match = _SPOTIFY_TRACK_URL_RE.search(line)
        if not match:
            continue
        canonical = canonicalize_spotify_url(match.group(0))
        if canonical not in seen:
            seen.add(canonical)
            urls.append(canonical)
    return urls


def _extract_first_error_url(lines: List[str]) -> Optional[str]:
    for line in lines:
        match = _YTDLP_ERR_URL_RE.search(line)
        if match:
            return match.group(1).rstrip(").,;")
    return None


def resolve_isolated_python() -> Optional[Path]:
    """Locate isolated .spotdl-venv / /opt/spotdl-venv Python interpreter if present."""
    backend_root = Path(__file__).resolve().parents[3]
    candidates = [
        Path("/opt/spotdl-venv/bin/python"),
        backend_root / ".spotdl-venv" / "Scripts" / "python.exe",
        backend_root / ".spotdl-venv" / "bin" / "python",
    ]
    for py_bin in candidates:
        if py_bin.exists():
            return py_bin
    return None


class SpotDLRunner:
    """Runs spotDL in a subprocess with live log streaming and clean cancellation."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @staticmethod
    def resolve_spotdl_prefix() -> List[str]:
        """Locate spotDL executable or isolated Python venv, falling back to current interpreter."""
        py_bin = resolve_isolated_python()
        if py_bin is not None:
            return [str(py_bin), "-m", "spotdl"]
        which_spotdl = shutil.which("spotdl")
        if which_spotdl:
            return [which_spotdl]
        return [sys.executable, "-m", "spotdl"]

    def build_command(
        self,
        query_or_url: Union[str, Sequence[str]],
        audio_format: str,
        *,
        cookies_path: Optional[Path] = None,
        audio_providers: Optional[List[str]] = None,
        save_errors_path: Optional[Path] = None,
    ) -> List[str]:
        """Construct the spotDL CLI invocation without mutating Spotify metadata."""
        fmt = "flac" if audio_format == "flac" else "mp3"
        providers = audio_providers or list(_DEFAULT_AUDIO_PROVIDERS)
        targets = (
            [canonicalize_spotify_url(item) for item in query_or_url if item.strip()]
            if isinstance(query_or_url, (list, tuple))
            else [canonicalize_spotify_url(query_or_url)]
        )
        cmd = [
            *self.resolve_spotdl_prefix(),
            "download",
            *targets,
            "--format",
            fmt,
            "--audio",
            *providers,
            "--threads",
            "1",
            f"--yt-dlp-args={_SPOTDL_YTDLP_SLEEP_ARGS}",
            "--output",
            "{artists} - {title}.{output-ext}",
            "--simple-tui",
            "--print-errors",
        ]
        if save_errors_path is not None:
            cmd.extend(["--save-errors", str(save_errors_path)])
        if cookies_path is not None:
            cmd.extend(["--cookie-file", str(cookies_path)])
        if fmt == "mp3":
            bitrate = "128k" if audio_format == "128" else "320k"
            cmd.extend(["--bitrate", bitrate])
        if self.settings.spotify_client_id.strip() and self.settings.spotify_client_secret.strip():
            cmd.extend(
                [
                    "--use-official-api",
                    "--client-id",
                    self.settings.spotify_client_id.strip(),
                    "--client-secret",
                    self.settings.spotify_client_secret.strip(),
                ]
            )
        return cmd

    @staticmethod
    def _resolve_ytdlp_prefix() -> List[str]:
        py_bin = resolve_isolated_python()
        if py_bin is not None:
            return [str(py_bin), "-m", "yt_dlp"]
        which_yt = shutil.which("yt-dlp")
        if which_yt:
            return [which_yt]
        return [sys.executable, "-m", "yt_dlp"]

    async def _probe_ytdlp_error(
        self,
        url: str,
        *,
        cookies_path: Optional[Path] = None,
        timeout: float = 12.0,
    ) -> Optional[str]:
        """Run a fast simulated yt-dlp check to surface the real cause hidden by spotDL."""
        cmd = [
            *self._resolve_ytdlp_prefix(),
            "--simulate",
            "--no-warnings",
            "--no-playlist",
            url,
        ]
        if cookies_path is not None and cookies_path.exists():
            cmd.extend(["--cookies", str(cookies_path)])
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                env=build_subprocess_env(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            try:
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                await self._terminate_process(proc)
                return None
            out = stdout.decode("utf-8", errors="replace")
            for raw in out.splitlines():
                line = raw.strip()
                if "ERROR:" in line:
                    return line
            tail = [ln.strip() for ln in out.splitlines() if ln.strip()]
            return tail[-1] if tail and proc.returncode != 0 else None
        except Exception as exc:
            logger.debug("yt-dlp error probe failed for %s: %s", url, exc)
            return None

    async def download(
        self,
        query_or_url: str,
        staging_dir: Path,
        *,
        quality: str = "auto",
        on_line: Optional[Callable[[str], None]] = None,
        on_process: Optional[Callable[[Optional[asyncio.subprocess.Process]], None]] = None,
        on_errors: Optional[Callable[[List[str]], None]] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> List[Path]:
        """Download Spotify URL/query into staging_dir, retrying failed tracks via fallback providers."""
        staging_dir.mkdir(parents=True, exist_ok=True)
        clean_target = canonicalize_spotify_url(query_or_url)
        prefer = self.settings.download_prefer_format.strip().lower()
        if quality in ("flac", "mp3", "320", "128"):
            target_fmt = quality
        else:
            target_fmt = "flac" if prefer == "flac" else "320"

        primary_errors: List[str] = []
        try:
            files = await self._run_once(
                clean_target,
                staging_dir,
                target_fmt,
                audio_providers=list(_DEFAULT_AUDIO_PROVIDERS),
                on_line=on_line,
                on_process=on_process,
                on_errors=primary_errors.extend,
                cancel_event=cancel_event,
            )
        except SpotDLError as first_exc:
            if collect_audio_files(staging_dir):
                files = collect_audio_files(staging_dir)
            else:
                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError("Download cancelled by user")

                err_text = str(first_exc)
                if "AudioProviderError" in err_text or "YT-DLP download error" in err_text:
                    fallback_fmt = "320" if (quality == "auto" and target_fmt == "flac") else target_fmt
                    rate_limited = _is_youtube_rate_limited(err_text)
                    fallback_providers = ["soundcloud"] if rate_limited else list(_FALLBACK_AUDIO_PROVIDERS)
                    logger.warning(
                        "spotDL hit AudioProviderError on primary provider; retrying with %s fallback.",
                        "/".join(fallback_providers),
                    )
                    if on_line:
                        on_line(
                            f"Primary audio source failed, retrying via {'/'.join(fallback_providers)}..."
                        )
                    try:
                        return await self._run_once(
                            clean_target,
                            staging_dir,
                            fallback_fmt,
                            audio_providers=fallback_providers,
                            on_line=on_line,
                            on_process=on_process,
                            cancel_event=cancel_event,
                        )
                    except SpotDLError as fallback_exc:
                        if (
                            "Underlying yt-dlp error:" in err_text
                            and "Underlying yt-dlp error:" not in str(fallback_exc)
                        ):
                            raise first_exc from fallback_exc
                        raise

                # Automatic fallback to 320kbps MP3 when auto mode requested FLAC and it failed
                if quality == "auto" and target_fmt == "flac":
                    logger.warning("spotDL FLAC download failed; falling back to 320kbps MP3.")
                    if on_line:
                        on_line("FLAC unavailable, falling back to 320kbps MP3...")
                    return await self._run_once(
                        clean_target,
                        staging_dir,
                        "320",
                        audio_providers=list(_DEFAULT_AUDIO_PROVIDERS),
                        on_line=on_line,
                        on_process=on_process,
                        cancel_event=cancel_event,
                    )
                raise

        if not primary_errors:
            return files

        failed_urls = _extract_failed_spotify_urls(primary_errors)
        if not failed_urls:
            logger.warning(
                "spotDL partial failure: %d error(s) after downloading %d file(s). Sample: %s",
                len(primary_errors),
                len(files),
                primary_errors[0],
            )
            if on_errors:
                on_errors(primary_errors)
            return files

        fallback_fmt = "320" if (quality == "auto" and target_fmt == "flac") else target_fmt
        rate_limited = _is_youtube_rate_limited("\n".join(primary_errors))
        retry_providers = ["soundcloud"] if rate_limited else list(_FALLBACK_AUDIO_PROVIDERS)
        logger.warning(
            "spotDL downloaded %d file(s) with %d failed track(s); retrying via %s in batches.",
            len(files),
            len(failed_urls),
            "/".join(retry_providers),
        )
        if on_line:
            on_line(f"Retrying {len(failed_urls)} failed track(s) via {'/'.join(retry_providers)}...")

        remaining_errors: List[str] = []
        stop_retries = False
        for start in range(0, len(failed_urls), _RETRY_BATCH_SIZE):
            if cancel_event is not None and cancel_event.is_set():
                raise asyncio.CancelledError("Download cancelled by user")
            batch = failed_urls[start : start + _RETRY_BATCH_SIZE]
            if stop_retries:
                for url in batch:
                    remaining_errors.append(f"{url} - Skipped retry (YouTube rate limit/cookie check)")
                continue

            batch_errors: List[str] = []
            try:
                await self._run_once(
                    batch,
                    staging_dir,
                    fallback_fmt,
                    audio_providers=list(retry_providers),
                    on_line=on_line,
                    on_process=on_process,
                    on_errors=batch_errors.extend,
                    cancel_event=cancel_event,
                )
            except SpotDLError as batch_exc:
                err_s = str(batch_exc)
                if not batch_errors:
                    batch_errors.append(err_s)
                if (
                    "Sign in to confirm" in err_s
                    or "cookies" in err_s.lower()
                    or _is_youtube_rate_limited(err_s)
                ):
                    stop_retries = True
                    seen_urls = set(_extract_failed_spotify_urls(batch_errors))
                    for url in batch:
                        if url not in seen_urls:
                            batch_errors.append(f"{url} - {err_s.splitlines()[0]}")
            remaining_errors.extend(batch_errors)

        all_files = collect_audio_files(staging_dir)
        if remaining_errors:
            logger.warning(
                "spotDL finished with %d file(s) and %d remaining failed track(s). First error: %s",
                len(all_files),
                len(remaining_errors),
                remaining_errors[0],
            )
            if on_errors:
                on_errors(remaining_errors)
        return all_files

    async def _run_once(
        self,
        query_or_url: Union[str, Sequence[str]],
        staging_dir: Path,
        audio_format: str,
        *,
        audio_providers: Optional[List[str]] = None,
        on_line: Optional[Callable[[str], None]],
        on_process: Optional[Callable[[Optional[asyncio.subprocess.Process]], None]],
        on_errors: Optional[Callable[[List[str]], None]] = None,
        cancel_event: Optional[asyncio.Event],
    ) -> List[Path]:
        cookies_path = prepare_cookies_copy(self.settings, staging_dir)
        save_errors_path = staging_dir / ".spotdl-errors.txt"
        save_errors_path.unlink(missing_ok=True)
        cmd = self.build_command(
            query_or_url,
            audio_format,
            cookies_path=cookies_path,
            audio_providers=audio_providers,
            save_errors_path=save_errors_path,
        )
        logger.info(
            "Executing spotDL in %s (providers=%s, cookies=%s): %s",
            staging_dir,
            ",".join(audio_providers or _DEFAULT_AUDIO_PROVIDERS),
            bool(cookies_path),
            " ".join(cmd[:6]),
        )

        recent_lines: List[str] = []
        error_lines: List[str] = []
        expect_continuation = False
        error_markers = (
            "Error:",
            "ERROR",
            "AudioProviderError",
            "FFmpegError",
            "SpotifyError",
            "LookupError",
            "Sign in to confirm",
        )
        underlying_ytdlp_error: Optional[str] = None
        all_saved_errors: List[str] = []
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
                        raw_line = await asyncio.wait_for(proc.stdout.readline(), timeout=0.5)
                    except asyncio.TimeoutError:
                        if proc.returncode is not None:
                            break
                        continue

                    if not raw_line:
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line:
                        recent_lines.append(line)
                        if len(recent_lines) > 30:
                            recent_lines.pop(0)
                        if expect_continuation and error_lines and not any(m in line for m in error_markers):
                            error_lines[-1] = f"{error_lines[-1]} {line}"
                            expect_continuation = False
                        elif any(marker in line for marker in error_markers):
                            error_lines.append(line)
                            if len(error_lines) > 5:
                                error_lines.pop(0)
                            expect_continuation = line.endswith(":") or line.endswith("-")
                        else:
                            expect_continuation = False
                        if on_line:
                            on_line(line)

                returncode = await proc.wait()
            finally:
                if on_process:
                    on_process(None)

            files = collect_audio_files(staging_dir)
            all_saved_errors = _read_saved_errors(save_errors_path)
            saved_errors = all_saved_errors[-5:]
            if not files or all_saved_errors:
                err_url = _extract_first_error_url(all_saved_errors or error_lines or recent_lines)
                if err_url:
                    underlying_ytdlp_error = await self._probe_ytdlp_error(
                        err_url,
                        cookies_path=cookies_path,
                    )
        finally:
            if cookies_path is not None:
                cookies_path.unlink(missing_ok=True)
            save_errors_path.unlink(missing_ok=True)

        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError("Download cancelled by user")

        used_cookies = cookies_path is not None
        chosen_errors = saved_errors or error_lines or recent_lines[-5:]
        if returncode != 0 and not files:
            tail = "\n".join(chosen_errors) if chosen_errors else f"exit code {returncode}"
            if underlying_ytdlp_error:
                tail = f"{tail}\nUnderlying yt-dlp error: {underlying_ytdlp_error}"
            logger.warning("spotDL failed (%s): %s", returncode, tail)
            raise SpotDLError(append_cookie_hint(f"spotDL failed ({returncode}): {tail}", used_cookies=used_cookies))
        if not files:
            reason = "\n".join(chosen_errors)
            if underlying_ytdlp_error:
                reason = f"{reason}\nUnderlying yt-dlp error: {underlying_ytdlp_error}" if reason else f"Underlying yt-dlp error: {underlying_ytdlp_error}"
            msg = f"spotDL completed without producing any audio files.{f' Details: {reason}' if reason else ''}"
            logger.warning("%s", msg)
            raise SpotDLError(append_cookie_hint(msg, used_cookies=used_cookies))

        if all_saved_errors and on_errors:
            reported = list(all_saved_errors)
            if underlying_ytdlp_error:
                reported[0] = append_cookie_hint(
                    f"{reported[0]} | Underlying yt-dlp error: {underlying_ytdlp_error}",
                    used_cookies=used_cookies,
                )
            on_errors(reported)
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
