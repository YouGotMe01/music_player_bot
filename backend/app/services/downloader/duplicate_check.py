"""Duplicate track detection against the indexed SQLite music library."""

from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Song

_BRACKET_QUALITY_RE = re.compile(
    r"\s*[\[(](?:\d+\s*kbps|flac|mp3|aac|opus|ogg|wav|lossless|hi-res|"
    r"masstamilan(?:\.[a-z]+)?|official\s*(?:audio|video)|hq|hd)[\])]",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^\w\s]", re.UNICODE)
_MULTI_SPACE_RE = re.compile(r"\s+")

_GENERIC_VALUES = {"", "unknown", "unknown artist", "unknown album", "untitled track"}


def normalize_tag_text(value: Optional[str]) -> str:
    """Normalize track/artist/album strings for resilient duplicate matching."""
    if not value:
        return ""
    cleaned = _BRACKET_QUALITY_RE.sub("", value)
    cleaned = _NON_ALNUM_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip().casefold()
    return "" if cleaned in _GENERIC_VALUES else cleaned


async def find_duplicate_song(
    session: AsyncSession,
    *,
    title: Optional[str],
    artist: Optional[str] = None,
    album: Optional[str] = None,
    duration: Optional[int] = None,
) -> Optional[Song]:
    """Return an existing available Song if it matches title + (album or artist or duration)."""
    norm_title = normalize_tag_text(title)
    if not norm_title:
        return None

    norm_artist = normalize_tag_text(artist)
    norm_album = normalize_tag_text(album)

    rows = (
        await session.execute(select(Song).where(Song.is_available.is_(True)))
    ).scalars().all()

    for song in rows:
        if normalize_tag_text(song.title) != norm_title:
            continue

        song_album = normalize_tag_text(song.album)
        song_artist = normalize_tag_text(song.artist)

        if norm_album and song_album and norm_album == song_album:
            return song
        if norm_artist and song_artist and norm_artist == song_artist:
            return song
        if duration and song.duration and abs(int(song.duration) - int(duration)) <= 3:
            return song

    return None
