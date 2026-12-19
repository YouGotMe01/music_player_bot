"""Automatic maintenance of Composer / Music Director playlists and cached tag enrichment."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
import re
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Playlist, PlaylistItem, Setting, Song
from app.services.composer_images import backfill_composer_covers
from app.services.metadata import resolve_metadata
from app.services.tamil_composers import (
    WIKIPEDIA_TAMIL_DIRECTORS,
    build_director_matcher,
    refresh_tamil_directors_from_wikipedia,
    resolve_song_composers,
)

logger = logging.getLogger(__name__)

COMPOSER_PREFIX = "composer:"
UNKNOWN_COMPOSER_KEY = f"{COMPOSER_PREFIX}__unknown__"
UNKNOWN_COMPOSER_NAME = "Unknown Composer"
WIKI_DIRECTORS_SETTING_KEY = "wikipedia_tamil_directors_json"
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
    """Map a composer name to (auto_key, display_name)."""
    if not raw_composer:
        return UNKNOWN_COMPOSER_KEY, UNKNOWN_COMPOSER_NAME
    cleaned = re.sub(r"\s+", " ", raw_composer).strip(" -|:\t\r\n")
    if not cleaned or cleaned.casefold() in _PLACEHOLDER_COMPOSERS:
        return UNKNOWN_COMPOSER_KEY, UNKNOWN_COMPOSER_NAME
    return f"{COMPOSER_PREFIX}{cleaned.casefold()}", cleaned


async def _load_cached_director_names(session: AsyncSession) -> List[str]:
    row = await session.get(Setting, WIKI_DIRECTORS_SETTING_KEY)
    if row and row.value:
        try:
            data = json.loads(row.value)
            if isinstance(data, list):
                return [str(x) for x in data if isinstance(x, str) and x.strip()]
        except json.JSONDecodeError:
            pass
    return list(WIKIPEDIA_TAMIL_DIRECTORS)


async def sync_composer_playlists(
    session: AsyncSession,
    director_names: Optional[Sequence[str]] = None,
    *,
    artwork_dir: Optional[Path] = None,
) -> None:
    """Create and update composer playlists for every composer whose songs exist in Telegram.

    Preserves user flags (`is_favorite`, `last_played_at`) on existing playlists and maintains an
    `Unknown Composer` playlist whenever any track lacks a matchable Composer / Music Director.
    """
    names_to_use = (
        list(director_names)
        if director_names is not None
        else await _load_cached_director_names(session)
    )
    matcher = build_director_matcher(names_to_use)

    song_rows = (
        await session.execute(
            select(Song.id, Song.title, Song.artist, Song.composer, Song.filename)
            .where(Song.is_available.is_(True))
            .order_by(Song.title.asc(), Song.id.asc())
        )
    ).all()

    desired_groups: Dict[str, Tuple[str, List[int]]] = {}
    for song_id, _title, artist, composer, filename in song_rows:
        matched_composers = resolve_song_composers(
            composer=composer,
            artist=artist,
            filename=filename,
            matcher=matcher,
        )
        if not matched_composers:
            group_pairs = [(UNKNOWN_COMPOSER_KEY, UNKNOWN_COMPOSER_NAME)]
        else:
            group_pairs = [normalize_composer_group(name) for name in matched_composers]

        for auto_key, display_name in group_pairs:
            if auto_key not in desired_groups:
                desired_groups[auto_key] = (display_name, [song_id])
            elif song_id not in desired_groups[auto_key][1]:
                desired_groups[auto_key][1].append(song_id)

    existing_playlists = (
        await session.execute(
            select(Playlist).where(Playlist.auto_key.like(f"{COMPOSER_PREFIX}%"))
        )
    ).scalars().all()
    by_key: Dict[str, Playlist] = {p.auto_key: p for p in existing_playlists if p.auto_key}

    changed = False
    removed_covers: List[str] = []
    for auto_key, playlist in list(by_key.items()):
        if auto_key not in desired_groups:
            if playlist.cover_image_filename:
                removed_covers.append(playlist.cover_image_filename)
            await session.delete(playlist)
            by_key.pop(auto_key, None)
            changed = True

    if changed:
        await session.flush()

    for auto_key, (display_name, _song_ids) in desired_groups.items():
        if auto_key not in by_key:
            desc = (
                "Tracks without a Composer / Music Director match"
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
        if changed:
            await session.commit()
        if removed_covers and artwork_dir is not None:
            covers_dir = artwork_dir / "playlists"
            for filename in removed_covers:
                (covers_dir / Path(filename).name).unlink(missing_ok=True)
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

    if removed_covers and artwork_dir is not None:
        covers_dir = artwork_dir / "playlists"
        for filename in removed_covers:
            (covers_dir / Path(filename).name).unlink(missing_ok=True)


async def enrich_cached_songs_and_sync_composers(
    session_factory: async_sessionmaker[AsyncSession],
    cache_dir: Path,
    artwork_dir: Path,
    *,
    refresh_wikipedia: bool = False,
    fetch_composer_covers: bool = False,
) -> None:
    """Populate tags from cached audio files, optionally refresh Wikipedia directors, and sync playlists."""
    try:
        fetched_directors: Optional[List[str]] = None
        if refresh_wikipedia:
            fetched_directors = await refresh_tamil_directors_from_wikipedia()

        async with session_factory() as session:
            if fetched_directors:
                setting = await session.get(Setting, WIKI_DIRECTORS_SETTING_KEY)
                encoded = json.dumps(fetched_directors)
                if setting is None:
                    session.add(Setting(key=WIKI_DIRECTORS_SETTING_KEY, value=encoded))
                elif setting.value != encoded:
                    setting.value = encoded
                await session.commit()

            candidates = (
                await session.execute(
                    select(Song).where(
                        Song.is_available.is_(True),
                        or_(
                            Song.composer.is_(None),
                            func.lower(Song.title) == func.lower(Song.composer),
                            func.lower(Song.title) == func.lower(Song.artist),
                        ),
                    )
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

            await sync_composer_playlists(
                session,
                director_names=fetched_directors,
                artwork_dir=artwork_dir,
            )

        if fetch_composer_covers:
            await backfill_composer_covers(session_factory, artwork_dir)
    except Exception as exc:
        logger.debug("Startup composer playlist sync skipped/failed: %s", exc)
