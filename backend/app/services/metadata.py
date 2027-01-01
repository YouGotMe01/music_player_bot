"""Audio metadata extraction, filename parsing, and format detection.

Metadata priority:
1. Embedded audio metadata (via mutagen)
2. Original filename parsing
3. Telegram-provided audio metadata
"""

from dataclasses import dataclass
from functools import lru_cache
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
    composer: Optional[str] = None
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
    """Resolve an audio MIME type from extension or Telegram fallback."""
    explicit_map = {
        ".mp3": "audio/mpeg",
        ".flac": "audio/flac",
        ".m4a": "audio/mp4",
        ".mp4": "audio/mp4",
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
    ext = Path(filename).suffix.lower() if filename else ""
    ext_mime = explicit_map.get(ext)

    if fallback:
        lower = fallback.lower().strip()
        if lower in _MIME_ALIASES:
            return _MIME_ALIASES[lower]
        if ext_mime and ext != ".mp3" and lower in ("audio/mpeg", "audio/mp3", "audio/x-mp3"):
            return ext_mime
        if lower.startswith("audio/") or lower in SUPPORTED_EXTRA_MIMES:
            return lower
    if ext_mime:
        return ext_mime
    if filename:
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


def _safe_tag_get(tags, key: str):
    """Fetch a tag value safely across formats (e.g. Vorbis rejects non-ASCII keys with ValueError)."""
    try:
        return tags.get(key)
    except (ValueError, KeyError, TypeError):
        return None


def _first_tag(tags, keys: tuple[str, ...]) -> Optional[str]:
    for key in keys:
        val = _safe_tag_get(tags, key)
        if not val:
            continue
        if isinstance(val, (list, tuple)):
            val = val[0]
        text_val = str(val).strip()
        if text_val:
            return text_val
    return None


def _clean_composer_value(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    cleaned = re.sub(r"\s+", " ", value).strip(" -|:\t\r\n")
    if not cleaned:
        return None
    if cleaned.casefold() in {
        "unknown",
        "unknown artist",
        "unknown composer",
        "various artists",
        "various",
        "n/a",
        "na",
        "none",
    }:
        return None
    return cleaned


def _extract_composer_from_raw(raw_audio) -> Optional[str]:
    tags = getattr(raw_audio, "tags", None)
    if not tags:
        return None

    for key in ("TCOM", "\xa9wrt", "TPE2", "aART", "composer", "albumartist"):
        val = _safe_tag_get(tags, key)
        if val is None:
            continue
        raw_text = getattr(val, "text", val)
        if isinstance(raw_text, (list, tuple)):
            raw_text = raw_text[0] if raw_text else None
        cleaned = _clean_composer_value(str(raw_text) if raw_text is not None else None)
        if cleaned:
            return cleaned

    if hasattr(tags, "keys"):
        for k in tags.keys():
            kl = str(k).lower()
            if (
                kl.startswith("txxx:")
                and any(
                    hint in kl for hint in ("composer", "music director", "music_director", "music:")
                )
            ) or kl in ("composer", "music director", "music_director"):
                frame = _safe_tag_get(tags, k)
                raw_text = getattr(frame, "text", frame)
                if isinstance(raw_text, (list, tuple)):
                    raw_text = raw_text[0] if raw_text else None
                cleaned = _clean_composer_value(str(raw_text) if raw_text is not None else None)
                if cleaned:
                    return cleaned
    return None


def _norm_compare(value: Optional[str]) -> str:
    if not value:
        return ""
    cleaned = re.sub(r"[.\u2013\u2014_\-]+", " ", value)
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip().casefold()


@lru_cache(maxsize=1)
def _known_composer_norms() -> frozenset[str]:
    """Normalized multi-word (or long unique) Tamil composer names for safe swap detection."""
    try:
        from app.services.tamil_composers import (
            COMPOSER_ALIASES,
            WIKIPEDIA_TAMIL_DIRECTORS,
            normalize_match_text,
        )

        names = set(WIKIPEDIA_TAMIL_DIRECTORS)
        for canonical, vals in COMPOSER_ALIASES.items():
            names.add(canonical)
            names.update(vals)
        norms = set()
        for n in names:
            norm = normalize_match_text(n)
            if norm and (" " in norm or len(norm) >= 9):
                norms.add(norm)
        return frozenset(norms)
    except Exception:
        return frozenset()


def _is_known_composer_exact(value: Optional[str]) -> bool:
    norm = _norm_compare(value)
    if not norm:
        return False
    return norm in _known_composer_norms()


def parse_caption_fields(caption: Optional[str]) -> dict[str, str]:
    """Extract structured metadata fields (title, artist, album, composer) from a Telegram caption."""
    fields: dict[str, str] = {}
    if not caption:
        return fields

    for line in caption.splitlines():
        line_clean = line.strip()
        if not line_clean or ":" not in line_clean:
            continue
        label, val = line_clean.split(":", 1)
        label_norm = label.strip().lower()
        val_clean = re.sub(r"\s+", " ", val).strip()
        if not val_clean:
            continue
        if label_norm in ("title", "song", "track") and "title" not in fields:
            fields["title"] = val_clean
        elif label_norm in ("artist", "performer", "singer", "singers") and "artist" not in fields:
            fields["artist"] = val_clean
        elif label_norm in ("movie", "album", "film") and "album" not in fields:
            fields["album"] = val_clean
        elif label_norm in ("composer", "music", "music director", "md") and "composer" not in fields:
            cleaned_comp = _clean_composer_value(val_clean)
            if cleaned_comp:
                fields["composer"] = cleaned_comp
    return fields


def parse_caption_metadata(caption: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Extract optional (album_or_movie, composer) fields from a Telegram message caption."""
    fields = parse_caption_fields(caption)
    return fields.get("album"), fields.get("composer")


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
    covr = _safe_tag_get(tags, "covr")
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
        composer = _clean_composer_value(
            _first_tag(tags, ("composer", "author", "writer", "albumartist"))
        )
        if title:
            result["title"] = title
        if artist:
            result["artist"] = artist
        if album:
            result["album"] = album
        if composer:
            result["composer"] = composer

    if "composer" not in result:
        raw_composer = _extract_composer_from_raw(raw_audio)
        if raw_composer:
            result["composer"] = raw_composer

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
    telegram_caption: Optional[str] = None,
    telegram_duration: Optional[int] = None,
    telegram_mime_type: Optional[str] = None,
    embedded_file_path: Optional[Path] = None,
) -> ExtractedMetadata:
    """Resolve final track metadata respecting priority:

    1. Embedded audio metadata (when local file is present)
    2. Structured Telegram caption fields (written verbatim from embedded tags on upload)
    3. Original filename (with swap guard for Title - Composer/Artist filenames)
    4. Telegram-provided audio metadata
    """
    embedded = extract_embedded_metadata(embedded_file_path) if embedded_file_path else {}
    fn_title, fn_artist, fn_album = parse_filename_metadata(filename)
    cap_fields = parse_caption_fields(telegram_caption)
    cap_title = cap_fields.get("title")
    cap_artist = cap_fields.get("artist")
    cap_album = cap_fields.get("album")
    cap_composer = cap_fields.get("composer")

    tg_title = telegram_title.strip() if telegram_title and telegram_title.strip() else None
    tg_artist = (
        telegram_performer.strip() if telegram_performer and telegram_performer.strip() else None
    )

    prefer_tg_over_fn = False
    if fn_title and fn_artist:
        nt = _norm_compare(fn_title)
        na = _norm_compare(fn_artist)
        ntg_t = _norm_compare(tg_title)
        ntg_a = _norm_compare(tg_artist)
        ncomp = _norm_compare(cap_composer)

        # Detect swapped Title - Artist / Title - Composer filenames via Telegram metadata
        if tg_title and (
            (ntg_a and nt == ntg_a and nt != ntg_t)
            or (ntg_t and na == ntg_t and nt != ntg_t)
            or (fn_album and ntg_t and _norm_compare(fn_album) == ntg_t and nt != ntg_t)
        ):
            prefer_tg_over_fn = True
        # Or when filename title matches caption composer or a known Tamil composer (and artist doesn't)
        elif (
            (ncomp and nt == ncomp and na != ncomp)
            or (_is_known_composer_exact(fn_title) and not _is_known_composer_exact(fn_artist))
        ):
            if fn_album:
                # 3-part "Album - Title - Composer" -> rotate into (title, artist, album)
                fn_album, fn_title, fn_artist = fn_artist, fn_album, fn_title
            else:
                fn_title, fn_artist = fn_artist, fn_title

    title = (
        embedded.get("title")
        or cap_title
        or (tg_title if prefer_tg_over_fn else None)
        or fn_title
        or tg_title
        or (Path(filename).stem if filename else None)
        or "Untitled Track"
    )
    artist = (
        embedded.get("artist")
        or cap_artist
        or (tg_artist if prefer_tg_over_fn else None)
        or fn_artist
        or tg_artist
        or "Unknown Artist"
    )
    album = embedded.get("album") or cap_album or fn_album or "Unknown Album"
    composer = embedded.get("composer") or cap_composer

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
        composer=composer,
        duration=duration,
        audio_codec=audio_codec,
        mime_type=mime_type,
        artwork_bytes=embedded.get("artwork_bytes"),
        artwork_mime=embedded.get("artwork_mime"),
    )
