"""Helpers for validating, storing, and safely passing Netscape cookies.txt to yt-dlp/spotDL."""

from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Optional, Tuple
import uuid

from app.config import Settings

MAX_COOKIES_FILE_BYTES = 2 * 1024 * 1024  # 2 MiB
_YOUTUBE_DOMAIN_SUFFIXES = (
    "youtube.com",
    "youtu.be",
    "google.com",
    "googlevideo.com",
)
_NETSCAPE_HEADERS = (
    "# netscape http cookie file",
    "# http cookie file",
)


@dataclass(frozen=True)
class CookiesStatus:
    """Safe summary metadata for the active cookies.txt file (never includes secrets)."""

    source_label: str
    path: Path
    size_bytes: int
    total_cookies: int
    youtube_cookies: int
    updated_at: str


def _is_youtube_domain(raw_domain: str) -> bool:
    domain = raw_domain.strip().lower().lstrip(".")
    return any(domain == suf or domain.endswith(f".{suf}") for suf in _YOUTUBE_DOMAIN_SUFFIXES)


def _count_and_validate_text(text: str) -> Tuple[int, int, bool]:
    has_header = False
    total = 0
    yt_count = 0

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if any(low.startswith(h) for h in _NETSCAPE_HEADERS):
            has_header = True
            continue
        if line.startswith("#") and not line.startswith("#HttpOnly_"):
            continue

        cookie_line = line[len("#HttpOnly_") :] if line.startswith("#HttpOnly_") else line
        parts = cookie_line.split("\t")
        if len(parts) < 7:
            continue
        domain, flag, path, secure, expires, name, _value = parts[:7]
        if not domain or flag.upper() not in ("TRUE", "FALSE") or not path or not name:
            continue
        total += 1
        if _is_youtube_domain(domain):
            yt_count += 1

    return total, yt_count, has_header


def validate_netscape_cookies(data: bytes) -> Tuple[str, int, int]:
    """Validate Netscape cookies.txt bytes and return (normalized_text, total_count, yt_count)."""
    if not data or not data.strip():
        raise ValueError("Uploaded cookies.txt file is empty.")
    if len(data) > MAX_COOKIES_FILE_BYTES:
        raise ValueError("cookies.txt exceeds the 2 MB size limit.")

    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("cookies.txt must be UTF-8 text in Netscape cookie format.") from exc

    normalized = decoded.replace("\r\n", "\n").replace("\r", "\n")
    total, yt_count, has_header = _count_and_validate_text(normalized)

    if total == 0:
        raise ValueError(
            "No valid Netscape cookie entries found. Export cookies in Netscape cookies.txt format "
            "(e.g. using 'Get cookies.txt LOCALLY')."
        )
    if not has_header:
        normalized = "# Netscape HTTP Cookie File\n\n" + normalized
    if not normalized.endswith("\n"):
        normalized += "\n"

    return normalized, total, yt_count


def _chmod_private(path: Path, mode: int) -> None:
    if os.name != "nt":
        with suppress(OSError):
            os.chmod(path, mode)


def save_cookies_file(settings: Settings, data: bytes) -> Tuple[Path, int, int]:
    """Validate and atomically save cookies.txt into cache_dir/cookies/cookies.txt."""
    normalized, total, yt_count = validate_netscape_cookies(data)
    cookies_dir = settings.cookies_dir_path
    cookies_dir.mkdir(parents=True, exist_ok=True)
    _chmod_private(cookies_dir, 0o700)

    dest = cookies_dir / "cookies.txt"
    tmp_path = cookies_dir / f".cookies.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp_path.write_text(normalized, encoding="utf-8", newline="\n")
        _chmod_private(tmp_path, 0o600)
        tmp_path.replace(dest)
        _chmod_private(dest, 0o600)
    finally:
        tmp_path.unlink(missing_ok=True)

    return dest, total, yt_count


def clear_uploaded_cookies(settings: Settings) -> bool:
    """Delete the bot-uploaded cookies.txt file if it exists."""
    dest = settings.cookies_dir_path / "cookies.txt"
    if dest.exists():
        dest.unlink()
        return True
    return False


def get_cookies_status(settings: Settings) -> Optional[CookiesStatus]:
    """Return safe status metadata for the currently active cookies.txt file, if any."""
    path = settings.resolved_cookies_file
    if path is None:
        return None

    try:
        stat = path.stat()
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        total, yt_count, _ = _count_and_validate_text(text)
    except OSError:
        return None

    explicit = settings.ytdlp_cookies_file.strip()
    uploaded = settings.cookies_dir_path / "cookies.txt"
    if explicit and path == Path(explicit).expanduser():
        source_label = "YTDLP_COOKIES_FILE"
    elif path == uploaded:
        source_label = "Uploaded via /cookies"
    else:
        source_label = "Root cookies.txt"

    updated_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return CookiesStatus(
        source_label=source_label,
        path=path,
        size_bytes=stat.st_size,
        total_cookies=total,
        youtube_cookies=yt_count,
        updated_at=updated_at,
    )


def prepare_cookies_copy(settings: Settings, staging_dir: Path) -> Optional[Path]:
    """Create a normalized per-task copy of the active cookies.txt inside staging_dir.

    Prevents concurrent yt-dlp/spotDL writeback races and handles read-only mounts and CRLF exports.
    """
    src = settings.resolved_cookies_file
    if src is None:
        return None
    try:
        raw = src.read_bytes()
        text = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    except OSError:
        return None
    if not text.strip():
        return None

    staging_dir.mkdir(parents=True, exist_ok=True)
    dest = staging_dir / f".cookies_{uuid.uuid4().hex[:6]}.txt"
    dest.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8", newline="\n")
    _chmod_private(dest, 0o600)
    return dest


def append_cookie_hint(message: str, *, used_cookies: bool) -> str:
    """Append an actionable /cookies hint when YouTube requests sign-in."""
    low = message.lower()
    if "sign in to confirm" in low or "not a bot" in low:
        if used_cookies:
            return (
                f"{message}\nHint: Your cookies.txt may be expired or revoked — "
                "export fresh YouTube cookies and upload them via /cookies in private chat."
            )
        return (
            f"{message}\nHint: Upload your YouTube cookies.txt via /cookies in private chat "
            "(or set YTDLP_COOKIES_FILE in .env)."
        )
    return message
