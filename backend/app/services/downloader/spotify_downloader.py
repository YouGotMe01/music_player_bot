"""Spotify track/album/playlist downloader powered by spotDL + yt-dlp."""

from __future__ import annotations

import asyncio
from contextlib import suppress
import logging
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Callable, Dict, List, Optional

from app.config import Settings
from app.services.downloader.cookies import append_cookie_hint, prepare_cookies_copy
from app.services.metadata import SUPPORTED_AUDIO_EXTENSIONS

logger = logging.getLogger(__name__)

_SPOTIFY_URL_RE = re.compile(
    r"^(?:https?://open\.spotify\.com/(?:intl-[a-z-]+/)?(?:track|album|playlist|artist)/[A-Za-z0-9]+|spotify:(?:track|album|playlist|artist):[A-Za-z0-9]+)",
    re.IGNORECASE,
)


class SpotDLError(RuntimeError):
    """Raised when spotDL fails to download tracks."""


def is_spotify_url(text: str) -> bool:
    """Return True if text is a Spotify track/album/playlist/artist URL or URI."""
    return bool(_SPOTIFY_URL_RE.match(text.strip()))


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
    """Return environment with ~/.spotdl prepended to PATH so ffmpeg/deno are always found."""
    env = os.environ.copy()
    spotdl_home = Path.home() / ".spotdl"
    if spotdl_home.exists():
        cur_path = env.get("PATH", "")
        env["PATH"] = f"{spotdl_home}{os.pathsep}{cur_path}" if cur_path else str(spotdl_home)
    return env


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
        query_or_url: str,
        audio_format: str,
        *,
        cookies_path: Optional[Path] = None,
    ) -> List[str]:
        """Construct the spotDL CLI invocation without mutating Spotify metadata."""
        fmt = "flac" if audio_format == "flac" else "mp3"
        cmd = [
            *self.resolve_spotdl_prefix(),
            "download",
            query_or_url.strip(),
            "--format",
            fmt,
            "--audio",
            "youtube-music",
            "youtube",
            "soundcloud",
            "--output",
            "{artists} - {title}.{output-ext}",
            "--simple-tui",
            "--print-errors",
        ]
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

    async def download(
        self,
        query_or_url: str,
        staging_dir: Path,
        *,
        quality: str = "auto",
        on_line: Optional[Callable[[str], None]] = None,
        on_process: Optional[Callable[[Optional[asyncio.subprocess.Process]], None]] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> List[Path]:
        """Download Spotify URL/query into staging_dir and return downloaded audio files."""
        staging_dir.mkdir(parents=True, exist_ok=True)
        prefer = self.settings.download_prefer_format.strip().lower()
        if quality in ("flac", "mp3", "320", "128"):
            target_fmt = quality
        else:
            target_fmt = "flac" if prefer == "flac" else "320"

        try:
            return await self._run_once(
                query_or_url,
                staging_dir,
                target_fmt,
                on_line=on_line,
                on_process=on_process,
                cancel_event=cancel_event,
            )
        except SpotDLError:
            # Automatic fallback to 320kbps MP3 when auto mode requested FLAC and it failed
            if quality == "auto" and target_fmt == "flac" and not collect_audio_files(staging_dir):
                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError("Download cancelled by user")
                logger.warning("spotDL FLAC download failed; falling back to 320kbps MP3.")
                if on_line:
                    on_line("FLAC unavailable, falling back to 320kbps MP3...")
                return await self._run_once(
                    query_or_url,
                    staging_dir,
                    "320",
                    on_line=on_line,
                    on_process=on_process,
                    cancel_event=cancel_event,
                )
            raise

    async def _run_once(
        self,
        query_or_url: str,
        staging_dir: Path,
        audio_format: str,
        *,
        on_line: Optional[Callable[[str], None]],
        on_process: Optional[Callable[[Optional[asyncio.subprocess.Process]], None]],
        cancel_event: Optional[asyncio.Event],
    ) -> List[Path]:
        cookies_path = prepare_cookies_copy(self.settings, staging_dir)
        cmd = self.build_command(query_or_url, audio_format, cookies_path=cookies_path)
        logger.info(
            "Executing spotDL in %s (cookies=%s): %s",
            staging_dir,
            bool(cookies_path),
            " ".join(cmd[:6]),
        )

        recent_lines: List[str] = []
        error_lines: List[str] = []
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
                        if any(
                            marker in line
                            for marker in (
                                "Error:",
                                "ERROR",
                                "AudioProviderError",
                                "FFmpegError",
                                "SpotifyError",
                                "Sign in to confirm",
                            )
                        ):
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
        used_cookies = cookies_path is not None
        if returncode != 0 and not files:
            tail = (
                "\n".join(error_lines or recent_lines[-5:])
                if (error_lines or recent_lines)
                else f"exit code {returncode}"
            )
            raise SpotDLError(append_cookie_hint(f"spotDL failed ({returncode}): {tail}", used_cookies=used_cookies))
        if not files:
            reason = "\n".join(error_lines or recent_lines[-5:])
            msg = f"spotDL completed without producing any audio files.{f' Details: {reason}' if reason else ''}"
            raise SpotDLError(append_cookie_hint(msg, used_cookies=used_cookies))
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
