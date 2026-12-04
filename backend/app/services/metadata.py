"""Audio metadata extraction, filename parsing, and format detection.

Metadata priority:
1. Embedded audio metadata (via mutagen)
2. Original filename parsing
3. Telegram-provided audio metadata
"""

from dataclasses import dataclass
import mimetypes
from pathlib import Path
import re
from typing import Optional

from mutagen import File as MutagenFile

SUPPORTED_AUDIO_EXTENSIONS = {
    ".mp3",
    ".flac",
    ".m4a",
    ".mp4",
    ".aac",
    ".ogg",
    ".oga",
    ".opus",
    ".wav",
    ".wma",
    ".aiff",
    ".aif",
    ".alac",
    ".webm",
}

SUPPORTED_MIME_PREFIXES = ("audio/",)
SUPPORTED_EXTRA_MIMES = {
    "application/ogg",
    "video/ogg",
}

_TRACK_PREFIX_RE = re.compile(r"^\s*(?:\[\d{1,3}\]|\d{1,3}\s*[-._)]\s*)")
_BRACKET_TAG_RE = re.compile(
    r"\s*[\[(](?:\d+\s*kbps|flac|mp3|aac|opus|ogg|wav|lossless|hi-res|24bit|16bit|"
    r"official\s*(?:audio|video|lyric\s*video|music\s*video)|lyrics?|hd|hq|cdrip|webrip)[\])]",
    re.IGNORECASE,
)


@dataclass
class ExtractedMetadata:
    """Normalized track metadata resolved across embedded, filename, and Telegram sources."""

    title: str
    artist: str
    album: str
    duration: Optional[int] = None
    audio_codec: Optional[str] = None
    mime_type: Optional[str] = None
    artwork_bytes: Optional[bytes] = None
    artwork_mime: Optional[str] = None


def is_supported_audio(
    filename: Optional[str] = None,
    mime_type: Optional[str] = None,
    is_telegram_audio: bool = False,
) -> bool:
    """Return True if the file or Telegram media represents an audio track."""
    if is_telegram_audio:
        return True
    if mime_type:
        mime_lower = mime_type.lower().strip()
        if mime_lower.startswith(SUPPORTED_MIME_PREFIXES) or mime_lower in SUPPORTED_EXTRA_MIMES:
            return True
    if filename:
        ext = Path(filename).suffix.lower()
        if ext in SUPPORTED_AUDIO_EXTENSIONS:
            return True
    return False


_MIME_ALIASES = {
    "audio/x-flac": "audio/flac",
    "audio/x-mp3": "audio/mpeg",
    "audio/mp3": "audio/mpeg",
    "audio/x-m4a": "audio/mp4",
    "audio/m4a": "audio/mp4",
    "audio/x-wav": "audio/wav",
}


def guess_mime_type(filename: Optional[str], fallback: Optional[str] = None) -> str:
    """Resolve an audio MIME type from fallback or filename extension."""
    if fallback:
        lower = fallback.lower().strip()
        if lower in _MIME_ALIASES:
            return _MIME_ALIASES[lower]
        if lower.startswith("audio/") or lower in SUPPORTED_EXTRA_MIMES:
            return lower
    if filename:
        ext = Path(filename).suffix.lower()
        explicit_map = {
            ".mp3": "audio/mpeg",
            ".flac": "audio/flac",
            ".m4a": "audio/mp4",
            ".aac": "audio/aac",
            ".ogg": "audio/ogg",
            ".oga": "audio/ogg",
            ".opus": "audio/opus",
            ".wav": "audio/wav",
            ".wma": "audio/x-ms-wma",
            ".aiff": "audio/aiff",
            ".aif": "audio/aiff",
            ".webm": "audio/webm",
        }
        if ext in explicit_map:
            return explicit_map[ext]
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            return guessed
    return fallback or "audio/mpeg"


def parse_filename_metadata(filename: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Parse (title, artist, album) heuristically from an audio filename."""
    if not filename:
        return None, None, None

    stem = Path(filename).stem
    cleaned = stem.replace("_", " ").strip()
    cleaned = _BRACKET_TAG_RE.sub("", cleaned).strip()
    cleaned = _TRACK_PREFIX_RE.sub("", cleaned).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -_")

    if not cleaned:
        return None, None, None

    parts = [p.strip() for p in re.split(r"\s+[-–—]\s+", cleaned) if p.strip()]
    if len(parts) >= 3:
        artist = parts[0]
        album = parts[1]
        title = " - ".join(parts[2:])
        return title, artist, album
    if len(parts) == 2:
        artist, title = parts[0], parts[1]
        return title, artist, None

    return cleaned, None, None


def _first_tag(tags, keys: tuple[str, ...]) -> Optional[str]:
    for key in keys:
        val = tags.get(key)
        if not val:
            continue
        if isinstance(val, (list, tuple)):
            val = val[0]
        text_val = str(val).strip()
        if text_val:
            return text_val
    return None


def _extract_artwork_from_mutagen(audio_file) -> tuple[Optional[bytes], Optional[str]]:
    """Extract embedded cover art bytes and MIME type across ID3, MP4, and FLAC."""
    if audio_file is None:
        return None, None

    # FLAC pictures
    pictures = getattr(audio_file, "pictures", None)
    if pictures:
        pic = pictures[0]
        return bytes(pic.data), getattr(pic, "mime", "image/jpeg")

    tags = getattr(audio_file, "tags", None)
    if not tags:
        return None, None

    # ID3 APIC frames
    if hasattr(tags, "getall"):
        apics = tags.getall("APIC")
        if apics:
            apic = apics[0]
            return bytes(apic.data), getattr(apic, "mime", "image/jpeg")

    # MP4 / M4A covr atom
    covr = tags.get("covr")
    if covr:
        cover = covr[0]
        data = bytes(cover)
        mime = "image/png" if getattr(cover, "imageformat", None) == 14 else "image/jpeg"
        return data, mime

    return None, None


def extract_embedded_metadata(file_path: Path) -> dict:
    """Extract embedded tags, duration, codec, and artwork using mutagen.

    Returns an empty dict safely if the file cannot be parsed or has no tags.
    """
    if not file_path.exists() or file_path.stat().st_size == 0:
        return {}

    try:
        easy_audio = MutagenFile(file_path, easy=True)
        raw_audio = MutagenFile(file_path, easy=False)
    except Exception:
        return {}

    result: dict = {}
    info = getattr(raw_audio, "info", None) or getattr(easy_audio, "info", None)
    if info is not None:
        length = getattr(info, "length", None)
        if length is not None and length > 0:
            result["duration"] = int(round(length))
        codec_name = getattr(info, "codec", None) or type(raw_audio or easy_audio).__name__
        if codec_name:
            result["audio_codec"] = str(codec_name).upper()

    tags = getattr(easy_audio, "tags", None)
    if tags:
        title = _first_tag(tags, ("title",))
        artist = _first_tag(tags, ("artist", "albumartist", "performer"))
        album = _first_tag(tags, ("album",))
        if title:
            result["title"] = title
        if artist:
            result["artist"] = artist
        if album:
            result["album"] = album

    art_bytes, art_mime = _extract_artwork_from_mutagen(raw_audio)
    if art_bytes:
        result["artwork_bytes"] = art_bytes
        result["artwork_mime"] = art_mime

    return result


def resolve_metadata(
    *,
    filename: Optional[str],
    telegram_title: Optional[str] = None,
    telegram_performer: Optional[str] = None,
    telegram_duration: Optional[int] = None,
    telegram_mime_type: Optional[str] = None,
    embedded_file_path: Optional[Path] = None,
) -> ExtractedMetadata:
    """Resolve final track metadata strictly respecting priority:

    1. Embedded audio metadata
    2. Original filename
    3. Telegram-provided audio metadata
    """
    embedded = extract_embedded_metadata(embedded_file_path) if embedded_file_path else {}
    fn_title, fn_artist, fn_album = parse_filename_metadata(filename)

    tg_title = telegram_title.strip() if telegram_title and telegram_title.strip() else None
    tg_artist = (
        telegram_performer.strip() if telegram_performer and telegram_performer.strip() else None
    )

    title = (
        embedded.get("title")
        or fn_title
        or tg_title
        or (Path(filename).stem if filename else None)
        or "Untitled Track"
    )
    artist = embedded.get("artist") or fn_artist or tg_artist or "Unknown Artist"
    album = embedded.get("album") or fn_album or "Unknown Album"

    duration = embedded.get("duration")
    if duration is None and telegram_duration and telegram_duration > 0:
        duration = int(telegram_duration)

    mime_type = guess_mime_type(filename, telegram_mime_type)
    audio_codec = embedded.get("audio_codec")
    if not audio_codec and filename:
        ext = Path(filename).suffix.lstrip(".").upper()
        if ext:
            audio_codec = ext

    return ExtractedMetadata(
        title=title,
        artist=artist,
        album=album,
        duration=duration,
        audio_codec=audio_codec,
        mime_type=mime_type,
        artwork_bytes=embedded.get("artwork_bytes"),
        artwork_mime=embedded.get("artwork_mime"),
    )
