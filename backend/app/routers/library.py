"""Library browsing, statistics, recently added, and synchronization endpoints."""

import asyncio
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Favorite, Playlist, Song
from app.routers.deps import get_db, get_favorite_song_ids, get_indexer, song_to_out
from app.schemas import (
    LibraryStatsResponse,
    PaginatedSongsResponse,
    SongOut,
    SyncProgressResponse,
    SyncRequest,
)
from app.security import require_current_user
from app.services.indexer import ChannelIndexer

router = APIRouter(
    prefix="/api/library",
    tags=["library"],
    dependencies=[Depends(require_current_user)],
)


@router.get("", response_model=PaginatedSongsResponse)
async def get_library(
    sort: Literal["recent", "title", "artist", "album"] = "recent",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    order_map = {
        "recent": Song.indexed_at.desc(),
        "title": Song.title.asc(),
        "artist": Song.artist.asc(),
        "album": Song.album.asc(),
    }
    base_filter = Song.is_available.is_(True)
    total = await session.scalar(select(func.count(Song.id)).where(base_filter)) or 0
    rows = (
        await session.execute(
            select(Song)
            .where(base_filter)
            .order_by(order_map[sort], Song.id.desc())
            .offset(offset)
            .limit(limit)
        )
    ).scalars().all()
    fav_ids = await get_favorite_song_ids(session, (s.id for s in rows))
    return PaginatedSongsResponse(
        items=[song_to_out(s, fav_ids) for s in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/recently-added", response_model=list[SongOut])
async def get_recently_added(
    limit: int = Query(default=20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
):
    rows = (
        await session.execute(
            select(Song)
            .where(Song.is_available.is_(True))
            .order_by(Song.indexed_at.desc(), Song.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    fav_ids = await get_favorite_song_ids(session, (s.id for s in rows))
    return [song_to_out(s, fav_ids) for s in rows]


@router.get("/random", response_model=list[SongOut])
async def get_random_songs(
    limit: int = Query(default=10, ge=1, le=50),
    exclude_ids: Optional[str] = Query(default=None),
    last_song_id: Optional[int] = Query(default=None),
    session: AsyncSession = Depends(get_db),
):
    excluded: list[int] = []
    if exclude_ids:
        for part in exclude_ids.split(","):
            part = part.strip()
            if part.isdigit():
                excluded.append(int(part))
                if len(excluded) >= 200:
                    break

    stmt = select(Song).where(Song.is_available.is_(True))
    if excluded:
        stmt = stmt.where(Song.id.notin_(excluded))
    rows = (await session.execute(stmt.order_by(func.random()).limit(limit))).scalars().all()

    # If the user has cycled through all songs in exclude_ids, pick randomly excluding only last_song_id
    if not rows:
        fallback = select(Song).where(Song.is_available.is_(True))
        if last_song_id is not None:
            fallback = fallback.where(Song.id != last_song_id)
        rows = (await session.execute(fallback.order_by(func.random()).limit(limit))).scalars().all()

    # Final fallback if library has only 1 track total
    if not rows:
        rows = (
            await session.execute(
                select(Song).where(Song.is_available.is_(True)).order_by(func.random()).limit(limit)
            )
        ).scalars().all()

    fav_ids = await get_favorite_song_ids(session, (s.id for s in rows))
    return [song_to_out(s, fav_ids) for s in rows]


@router.get("/stats", response_model=LibraryStatsResponse)
async def get_library_stats(session: AsyncSession = Depends(get_db)):
    total_songs = await session.scalar(select(func.count(Song.id))) or 0
    available_songs = (
        await session.scalar(select(func.count(Song.id)).where(Song.is_available.is_(True))) or 0
    )
    total_duration = (
        await session.scalar(
            select(func.coalesce(func.sum(Song.duration), 0)).where(Song.is_available.is_(True))
        )
        or 0
    )
    total_size = (
        await session.scalar(
            select(func.coalesce(func.sum(Song.file_size), 0)).where(Song.is_available.is_(True))
        )
        or 0
    )
    total_playlists = await session.scalar(select(func.count(Playlist.id))) or 0
    total_favorites = await session.scalar(select(func.count(Favorite.id))) or 0

    return LibraryStatsResponse(
        total_songs=total_songs,
        available_songs=available_songs,
        unavailable_songs=max(0, total_songs - available_songs),
        total_playlists=total_playlists,
        total_favorites=total_favorites,
        total_duration_seconds=int(total_duration),
        total_size_bytes=int(total_size),
    )


@router.post("/sync", response_model=SyncProgressResponse)
async def trigger_sync(
    payload: Optional[SyncRequest] = None,
    wait: bool = Query(default=False),
    indexer: ChannelIndexer = Depends(get_indexer),
):
    full_rescan = payload.full_rescan if payload else False
    if wait:
        progress = await indexer.sync_all(full_rescan=full_rescan)
        return SyncProgressResponse(**progress.to_dict())

    if not indexer.progress.is_running:
        asyncio.create_task(indexer.sync_all(full_rescan=full_rescan))
        await asyncio.sleep(0)
    return SyncProgressResponse(**indexer.progress.to_dict())
