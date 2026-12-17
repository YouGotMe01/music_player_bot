"""Automatic maintenance of Composer / Music Director playlists and cached tag enrichment."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import re
from typing import Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Playlist, PlaylistItem, Song
from app.services.metadata import resolve_metadata

logger = logging.getLogger(__name__)

COMPOSER_PREFIX = "composer:"
UNKNOWN_COMPOSER_KEY = f"{COMPOSER_PREFIX}__unknown__"
UNKNOWN_COMPOSER_NAME = "Unknown Composer"
_PLACEHOLDER_COMPOSERS = {
    "unknown",
    "unknown artist",
    "unknown composer",
    "various artists",
    "various",
    "n/a",
    "na",
    "none",
}


def normalize_composer_group(raw_composer: Optional[str]) -> Tuple[str, str]:
    """Map a track's composer field to (auto_key, display_name)."""
    if not raw_composer:
        return UNKNOWN_COMPOSER_KEY, UNKNOWN_COMPOSER_NAME
    cleaned = re.sub(r"\s+", " ", raw_composer).strip(" -|:\t\r\n")
    if not cleaned or cleaned.casefold() in _PLACEHOLDER_COMPOSERS:
        return UNKNOWN_COMPOSER_KEY, UNKNOWN_COMPOSER_NAME
    return f"{COMPOSER_PREFIX}{cleaned.casefold()}", cleaned


async def sync_composer_playlists(session: AsyncSession) -> None:
    """Ensure auto playlists match every available track's resolved composer (including Unknown Composer)."""
    song_rows = (
        await session.execute(
            select(Song.id, Song.composer)
            .where(Song.is_available.is_(True))
            .order_by(Song.title.asc(), Song.id.asc())
        )
    ).all()

    desired_groups: Dict[str, Tuple[str, List[int]]] = {}
    for song_id, raw_composer in song_rows:
        auto_key, display_name = normalize_composer_group(raw_composer)
        if auto_key not in desired_groups:
            desired_groups[auto_key] = (display_name, [song_id])
        else:
            desired_groups[auto_key][1].append(song_id)

    existing_playlists = (
        await session.execute(
            select(Playlist).where(Playlist.auto_key.like(f"{COMPOSER_PREFIX}%"))
        )
    ).scalars().all()
    by_key: Dict[str, Playlist] = {p.auto_key: p for p in existing_playlists if p.auto_key}

    # Remove auto composer playlists whose songs were deleted or re-assigned elsewhere
    changed = False
    for auto_key, playlist in list(by_key.items()):
        if auto_key not in desired_groups:
            await session.delete(playlist)
            by_key.pop(auto_key, None)
            changed = True

    if changed:
        await session.flush()

    # Create missing composer playlists
    for auto_key, (display_name, _song_ids) in desired_groups.items():
        if auto_key not in by_key:
            desc = (
                "Tracks without a Composer / Music Director tag"
                if auto_key == UNKNOWN_COMPOSER_KEY
                else f"Songs composed by {display_name}"
            )
            pl = Playlist(name=display_name, description=desc, auto_key=auto_key)
            session.add(pl)
            by_key[auto_key] = pl
            changed = True

    if changed:
        await session.flush()

    if not by_key:
        return

    managed_ids = [pl.id for pl in by_key.values()]
    existing_items = (
        await session.execute(
            select(PlaylistItem)
            .where(PlaylistItem.playlist_id.in_(managed_ids))
            .order_by(PlaylistItem.playlist_id.asc(), PlaylistItem.position.asc(), PlaylistItem.id.asc())
        )
    ).scalars().all()

    items_by_pid: Dict[int, List[PlaylistItem]] = {pid: [] for pid in managed_ids}
    for item in existing_items:
        items_by_pid.setdefault(item.playlist_id, []).append(item)

    for auto_key, (_display_name, desired_song_ids) in desired_groups.items():
        pl = by_key[auto_key]
        desired_set = set(desired_song_ids)
        current_items = items_by_pid.get(pl.id, [])
        kept_ids: set[int] = set()
        next_pos = 0

        for item in current_items:
            if item.song_id not in desired_set:
                await session.delete(item)
                changed = True
            else:
                kept_ids.add(item.song_id)
                if item.position != next_pos:
                    item.position = next_pos
                    changed = True
                next_pos += 1

        for sid in desired_song_ids:
            if sid not in kept_ids:
                session.add(PlaylistItem(playlist_id=pl.id, song_id=sid, position=next_pos))
                next_pos += 1
                changed = True

    if changed:
        await session.commit()


async def enrich_cached_songs_and_sync_composers(
    session_factory: async_sessionmaker[AsyncSession],
    cache_dir: Path,
    artwork_dir: Path,
) -> None:
    """Populate composer/album metadata from already-cached audio files and sync composer playlists."""
    try:
        async with session_factory() as session:
            candidates = (
                await session.execute(
                    select(Song).where(Song.is_available.is_(True), Song.composer.is_(None))
                )
            ).scalars().all()

            for db_song in candidates:
                cached_file = next(
                    (
                        p
                        for p in cache_dir.glob(f"{db_song.id}.*")
                        if p.is_file() and not p.name.endswith(".part") and p.stat().st_size > 0
                    ),
                    None,
                )
                if cached_file is None:
                    continue

                meta = await asyncio.to_thread(
                    resolve_metadata,
                    filename=db_song.filename,
                    embedded_file_path=cached_file,
                )
                if meta.title and meta.title != "Untitled Track":
                    db_song.title = meta.title
                if meta.artist and meta.artist != "Unknown Artist":
                    db_song.artist = meta.artist
                if meta.album and meta.album != "Unknown Album":
                    db_song.album = meta.album
                if meta.composer:
                    db_song.composer = meta.composer
                if meta.duration and not db_song.duration:
                    db_song.duration = meta.duration
                if meta.artwork_bytes and not db_song.artwork_reference:
                    art_path = artwork_dir / f"{db_song.id}.img"
                    artwork_dir.mkdir(parents=True, exist_ok=True)
                    await asyncio.to_thread(art_path.write_bytes, meta.artwork_bytes)
                    db_song.artwork_reference = f"embedded:{db_song.id}"

            await sync_composer_playlists(session)
    except Exception as exc:
        logger.debug("Startup composer playlist sync skipped/failed: %s", exc)
