"""Playlist CRUD, song membership, reordering, and duplication endpoints."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Playlist, PlaylistItem, Song, utc_now
from app.routers.deps import get_db, get_favorite_song_ids, song_to_out
from app.schemas import (
    PlaylistAddSongRequest,
    PlaylistCreateRequest,
    PlaylistDetailOut,
    PlaylistOut,
    PlaylistReorderRequest,
    PlaylistUpdateRequest,
)
from app.security import require_current_user

router = APIRouter(
    prefix="/api/playlists",
    tags=["playlists"],
    dependencies=[Depends(require_current_user)],
)


async def _get_playlist_stats_map(
    session: AsyncSession, playlist_id: Optional[int] = None
) -> tuple[dict[int, int], dict[int, int]]:
    """Return song_count and first artwork-bearing cover_song_id per playlist."""
    stmt = (
        select(PlaylistItem.playlist_id, Song.id, Song.artwork_reference)
        .join(Song, PlaylistItem.song_id == Song.id)
        .order_by(
            PlaylistItem.playlist_id.asc(),
            PlaylistItem.position.asc(),
            PlaylistItem.id.asc(),
        )
    )
    if playlist_id is not None:
        stmt = stmt.where(PlaylistItem.playlist_id == playlist_id)

    rows = (await session.execute(stmt)).all()
    counts: dict[int, int] = {}
    covers: dict[int, int] = {}
    for pid, song_id, artwork_ref in rows:
        counts[pid] = counts.get(pid, 0) + 1
        if pid not in covers and artwork_ref:
            covers[pid] = song_id
    return counts, covers


def _playlist_to_out(
    playlist: Playlist, song_count: int = 0, cover_song_id: Optional[int] = None
) -> PlaylistOut:
    return PlaylistOut(
        id=playlist.id,
        name=playlist.name,
        description=playlist.description,
        auto_key=playlist.auto_key,
        is_favorite=bool(playlist.is_favorite),
        song_count=song_count,
        cover_song_id=cover_song_id,
        last_played_at=playlist.last_played_at,
        created_at=playlist.created_at,
        updated_at=playlist.updated_at,
    )


@router.get("", response_model=list[PlaylistOut])
async def list_playlists(session: AsyncSession = Depends(get_db)):
    playlists = (
        await session.execute(
            select(Playlist).order_by(
                Playlist.last_played_at.is_(None).asc(),
                Playlist.last_played_at.desc(),
                Playlist.is_favorite.desc(),
                Playlist.updated_at.desc(),
                Playlist.id.desc(),
            )
        )
    ).scalars().all()
    counts, covers = await _get_playlist_stats_map(session)
    return [
        _playlist_to_out(p, counts.get(p.id, 0), covers.get(p.id))
        for p in playlists
    ]


@router.post("", response_model=PlaylistOut, status_code=status.HTTP_201_CREATED)
async def create_playlist(
    payload: PlaylistCreateRequest,
    session: AsyncSession = Depends(get_db),
):
    playlist = Playlist(name=payload.name.strip(), description=payload.description.strip())
    session.add(playlist)
    await session.commit()
    await session.refresh(playlist)
    return _playlist_to_out(playlist, 0, None)


@router.get("/{playlist_id}", response_model=PlaylistDetailOut)
async def get_playlist(playlist_id: int, session: AsyncSession = Depends(get_db)):
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")

    rows = (
        await session.execute(
            select(Song)
            .join(PlaylistItem, PlaylistItem.song_id == Song.id)
            .where(PlaylistItem.playlist_id == playlist_id)
            .order_by(PlaylistItem.position.asc(), PlaylistItem.id.asc())
        )
    ).scalars().all()
    fav_ids = await get_favorite_song_ids(session, (s.id for s in rows))
    cover_song_id = next((s.id for s in rows if s.artwork_reference), None)
    return PlaylistDetailOut(
        id=playlist.id,
        name=playlist.name,
        description=playlist.description,
        auto_key=playlist.auto_key,
        is_favorite=bool(playlist.is_favorite),
        song_count=len(rows),
        cover_song_id=cover_song_id,
        last_played_at=playlist.last_played_at,
        created_at=playlist.created_at,
        updated_at=playlist.updated_at,
        songs=[song_to_out(s, fav_ids) for s in rows],
    )


async def _set_playlist_favorite(
    playlist_id: int, is_favorite: bool, session: AsyncSession
) -> PlaylistOut:
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")
    playlist.is_favorite = is_favorite
    await session.commit()
    await session.refresh(playlist)
    counts, covers = await _get_playlist_stats_map(session, playlist.id)
    return _playlist_to_out(playlist, counts.get(playlist.id, 0), covers.get(playlist.id))


@router.post("/{playlist_id}/favorite", response_model=PlaylistOut)
async def add_playlist_favorite(playlist_id: int, session: AsyncSession = Depends(get_db)):
    """Pin a playlist (such as a favorite Composer / Music Director) on the Home screen."""
    return await _set_playlist_favorite(playlist_id, True, session)


@router.delete("/{playlist_id}/favorite", response_model=PlaylistOut)
async def remove_playlist_favorite(playlist_id: int, session: AsyncSession = Depends(get_db)):
    """Unpin a playlist from favorite status."""
    return await _set_playlist_favorite(playlist_id, False, session)


@router.post("/{playlist_id}/played", response_model=PlaylistOut)
async def mark_playlist_played(playlist_id: int, session: AsyncSession = Depends(get_db)):
    """Record when a playlist was last played so Home keeps recently played playlists on top."""
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")
    playlist.last_played_at = utc_now()
    await session.commit()
    await session.refresh(playlist)
    counts, covers = await _get_playlist_stats_map(session, playlist.id)
    return _playlist_to_out(playlist, counts.get(playlist.id, 0), covers.get(playlist.id))


@router.patch("/{playlist_id}", response_model=PlaylistOut)
async def update_playlist(
    playlist_id: int,
    payload: PlaylistUpdateRequest,
    session: AsyncSession = Depends(get_db),
):
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")

    if payload.name is not None:
        playlist.name = payload.name.strip()
    if payload.description is not None:
        playlist.description = payload.description.strip()
    playlist.updated_at = utc_now()
    await session.commit()
    await session.refresh(playlist)
    counts, covers = await _get_playlist_stats_map(session, playlist.id)
    return _playlist_to_out(playlist, counts.get(playlist.id, 0), covers.get(playlist.id))


@router.delete("/{playlist_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_playlist(playlist_id: int, session: AsyncSession = Depends(get_db)):
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")
    await session.delete(playlist)
    await session.commit()


@router.post("/{playlist_id}/songs", response_model=PlaylistDetailOut)
async def add_song_to_playlist(
    playlist_id: int,
    payload: PlaylistAddSongRequest,
    session: AsyncSession = Depends(get_db),
):
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")
    song = await session.get(Song, payload.song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")

    existing = await session.scalar(
        select(PlaylistItem).where(
            PlaylistItem.playlist_id == playlist_id,
            PlaylistItem.song_id == payload.song_id,
        )
    )
    if existing is None:
        max_pos = await session.scalar(
            select(func.coalesce(func.max(PlaylistItem.position), -1)).where(
                PlaylistItem.playlist_id == playlist_id
            )
        )
        session.add(
            PlaylistItem(
                playlist_id=playlist_id,
                song_id=payload.song_id,
                position=int(max_pos) + 1,
            )
        )
        playlist.updated_at = utc_now()
        await session.commit()

    return await get_playlist(playlist_id, session)


@router.delete("/{playlist_id}/songs/{song_id}", response_model=PlaylistDetailOut)
async def remove_song_from_playlist(
    playlist_id: int,
    song_id: int,
    session: AsyncSession = Depends(get_db),
):
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")

    item = await session.scalar(
        select(PlaylistItem).where(
            PlaylistItem.playlist_id == playlist_id,
            PlaylistItem.song_id == song_id,
        )
    )
    if item is not None:
        await session.delete(item)
        await session.flush()

        # Re-normalize remaining positions sequentially inside the same transaction
        remaining = (
            await session.execute(
                select(PlaylistItem)
                .where(PlaylistItem.playlist_id == playlist_id)
                .order_by(PlaylistItem.position.asc(), PlaylistItem.id.asc())
            )
        ).scalars().all()
        for idx, rem in enumerate(remaining):
            rem.position = idx
        playlist.updated_at = utc_now()
        await session.commit()

    return await get_playlist(playlist_id, session)


@router.put("/{playlist_id}/reorder", response_model=PlaylistDetailOut)
async def reorder_playlist(
    playlist_id: int,
    payload: PlaylistReorderRequest,
    session: AsyncSession = Depends(get_db),
):
    playlist = await session.get(Playlist, playlist_id)
    if playlist is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")

    items = (
        await session.execute(
            select(PlaylistItem).where(PlaylistItem.playlist_id == playlist_id)
        )
    ).scalars().all()
    by_song_id = {item.song_id: item for item in items}

    pos = 0
    assigned = set()
    for sid in payload.song_ids:
        if sid in by_song_id and sid not in assigned:
            by_song_id[sid].position = pos
            assigned.add(sid)
            pos += 1
    for item in items:
        if item.song_id not in assigned:
            item.position = pos
            pos += 1

    playlist.updated_at = utc_now()
    await session.commit()
    return await get_playlist(playlist_id, session)


@router.post("/{playlist_id}/duplicate", response_model=PlaylistOut, status_code=status.HTTP_201_CREATED)
async def duplicate_playlist(playlist_id: int, session: AsyncSession = Depends(get_db)):
    source = await session.get(Playlist, playlist_id)
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Playlist not found")

    copy = Playlist(
        name=f"{source.name} (Copy)",
        description=source.description,
    )
    session.add(copy)
    await session.flush()

    source_items = (
        await session.execute(
            select(PlaylistItem)
            .where(PlaylistItem.playlist_id == playlist_id)
            .order_by(PlaylistItem.position.asc())
        )
    ).scalars().all()
    for item in source_items:
        session.add(
            PlaylistItem(
                playlist_id=copy.id,
                song_id=item.song_id,
                position=item.position,
            )
        )
    await session.commit()
    await session.refresh(copy)
    counts, covers = await _get_playlist_stats_map(session, copy.id)
    return _playlist_to_out(copy, counts.get(copy.id, len(source_items)), covers.get(copy.id))
