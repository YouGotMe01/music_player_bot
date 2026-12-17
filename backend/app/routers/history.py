"""Playback history, recently played, and persistent player queue/position state endpoints."""

import json
import time
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PlaybackHistory, Playlist, PlaylistItem, Setting, Song
from app.routers.deps import get_db, get_favorite_song_ids, song_to_out
from app.schemas import (
    HistoryCreateRequest,
    HistoryEntryOut,
    PlaybackStateOut,
    PlaybackStateUpdateRequest,
)
from app.security import require_current_user

PLAYBACK_STATE_SETTING_KEY = "playback_state_json"

router = APIRouter(
    prefix="/api/history",
    tags=["history"],
    dependencies=[Depends(require_current_user)],
)


@router.get("", response_model=list[HistoryEntryOut])
async def get_history(
    limit: int = Query(default=30, ge=1, le=200),
    unique: bool = Query(default=False, description="Deduplicate by song_id keeping latest play"),
    session: AsyncSession = Depends(get_db),
):
    fetch_limit = limit * 4 if unique else limit
    rows = (
        await session.execute(
            select(PlaybackHistory, Song)
            .join(Song, PlaybackHistory.song_id == Song.id)
            .order_by(PlaybackHistory.played_at.desc(), PlaybackHistory.id.desc())
            .limit(fetch_limit)
        )
    ).all()

    if unique:
        deduped = []
        seen = set()
        for entry, song in rows:
            if song.id not in seen:
                seen.add(song.id)
                deduped.append((entry, song))
                if len(deduped) >= limit:
                    break
        rows = deduped

    fav_ids = await get_favorite_song_ids(session, (song.id for _, song in rows))
    return [
        HistoryEntryOut(
            id=entry.id,
            played_at=entry.played_at,
            completed=entry.completed,
            song=song_to_out(song, fav_ids),
        )
        for entry, song in rows
    ]


@router.post("", response_model=HistoryEntryOut, status_code=status.HTTP_201_CREATED)
async def record_history(
    payload: HistoryCreateRequest,
    session: AsyncSession = Depends(get_db),
):
    song = await session.get(Song, payload.song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")

    entry = PlaybackHistory(song_id=song.id, completed=payload.completed)
    session.add(entry)
    await session.commit()
    await session.refresh(entry)
    fav_ids = await get_favorite_song_ids(session, [song.id])
    return HistoryEntryOut(
        id=entry.id,
        played_at=entry.played_at,
        completed=entry.completed,
        song=song_to_out(song, fav_ids),
    )


async def _fallback_state_from_history(session: AsyncSession) -> PlaybackStateOut:
    """Restore queue/song from PlaybackHistory (and matching recent playlist) when no explicit state exists."""
    rows = (
        await session.execute(
            select(PlaybackHistory, Song)
            .join(Song, PlaybackHistory.song_id == Song.id)
            .where(Song.is_available.is_(True))
            .order_by(PlaybackHistory.played_at.desc(), PlaybackHistory.id.desc())
            .limit(40)
        )
    ).all()
    if not rows:
        return PlaybackStateOut()

    latest_song = rows[0][1]

    # If a recently played playlist contains the last played song, restore its full playlist queue
    recent_playlists = (
        await session.execute(
            select(Playlist)
            .where(Playlist.last_played_at.is_not(None))
            .order_by(Playlist.last_played_at.desc(), Playlist.id.desc())
            .limit(5)
        )
    ).scalars().all()
    for pl in recent_playlists:
        pl_songs = (
            await session.execute(
                select(Song)
                .join(PlaylistItem, PlaylistItem.song_id == Song.id)
                .where(PlaylistItem.playlist_id == pl.id, Song.is_available.is_(True))
                .order_by(PlaylistItem.position.asc(), PlaylistItem.id.asc())
            )
        ).scalars().all()
        idx = next((i for i, s in enumerate(pl_songs) if s.id == latest_song.id), -1)
        if idx >= 0:
            fav_ids = await get_favorite_song_ids(session, (s.id for s in pl_songs))
            out_songs = [song_to_out(s, fav_ids) for s in pl_songs]
            return PlaybackStateOut(
                queue=out_songs,
                original_queue=out_songs,
                current_index=idx,
                position_seconds=0.0,
                context_playlist_id=pl.id,
                context_name=pl.name,
            )

    deduped_songs: list[Song] = []
    seen: set[int] = set()
    for _entry, song in rows:
        if song.id not in seen:
            seen.add(song.id)
            deduped_songs.append(song)
            if len(deduped_songs) >= 15:
                break

    fav_ids = await get_favorite_song_ids(session, (s.id for s in deduped_songs))
    out_songs = [song_to_out(s, fav_ids) for s in deduped_songs]
    return PlaybackStateOut(
        queue=out_songs,
        original_queue=out_songs,
        current_index=0,
        position_seconds=0.0,
    )


@router.get("/state", response_model=PlaybackStateOut)
async def get_playback_state(session: AsyncSession = Depends(get_db)):
    """Return the last persisted player queue, active song, and resume timestamp."""
    row = await session.get(Setting, PLAYBACK_STATE_SETTING_KEY)
    if row is None or not row.value:
        return await _fallback_state_from_history(session)

    try:
        data = json.loads(row.value)
    except json.JSONDecodeError:
        return await _fallback_state_from_history(session)

    if data.get("cleared"):
        return PlaybackStateOut(updated_at=data.get("updated_at"))

    q_ids = [int(x) for x in data.get("queue_song_ids", []) if isinstance(x, int)]
    orig_ids = [int(x) for x in data.get("original_queue_song_ids", []) if isinstance(x, int)]
    if not q_ids:
        return await _fallback_state_from_history(session)

    all_ids = list(dict.fromkeys([*q_ids, *orig_ids]))
    songs_by_id = {
        s.id: s
        for s in (
            await session.execute(
                select(Song).where(Song.id.in_(all_ids), Song.is_available.is_(True))
            )
        ).scalars().all()
    }
    queue_songs = [songs_by_id[sid] for sid in q_ids if sid in songs_by_id]
    if not queue_songs:
        return PlaybackStateOut(updated_at=data.get("updated_at"))

    orig_songs = [songs_by_id[sid] for sid in orig_ids if sid in songs_by_id] or list(queue_songs)
    fav_ids = await get_favorite_song_ids(
        session, {s.id for s in queue_songs} | {s.id for s in orig_songs}
    )

    queue_out = [song_to_out(s, fav_ids) for s in queue_songs]
    orig_out = [song_to_out(s, fav_ids) for s in orig_songs]

    current_song_id = data.get("current_song_id")
    idx = -1
    if isinstance(current_song_id, int):
        idx = next((i for i, s in enumerate(queue_out) if s.id == current_song_id), -1)
    if idx < 0:
        saved_idx = data.get("current_index", 0)
        if isinstance(saved_idx, int) and len(queue_out) > 0:
            idx = max(0, min(saved_idx, len(queue_out) - 1))
        else:
            idx = 0

    pos = float(data.get("position_seconds") or 0.0)
    if pos < 0:
        pos = 0.0
    cur_dur = queue_out[idx].duration
    if cur_dur and pos > cur_dur:
        pos = max(0.0, float(cur_dur) - 1.0)

    repeat_mode = data.get("repeat_mode", "off")
    if repeat_mode not in ("off", "all", "one"):
        repeat_mode = "off"

    ctx_pid: Optional[int] = data.get("context_playlist_id")
    if not isinstance(ctx_pid, int):
        ctx_pid = None

    return PlaybackStateOut(
        queue=queue_out,
        original_queue=orig_out,
        current_index=idx,
        position_seconds=pos,
        shuffle=bool(data.get("shuffle", False)),
        repeat_mode=repeat_mode,
        context_playlist_id=ctx_pid,
        context_name=data.get("context_name") or None,
        updated_at=data.get("updated_at"),
    )


@router.put("/state", response_model=PlaybackStateOut)
async def save_playback_state(
    payload: PlaybackStateUpdateRequest,
    session: AsyncSession = Depends(get_db),
):
    """Persist the player's current queue, active song, and resume timestamp."""
    serialized = json.dumps(
        {
            "queue_song_ids": payload.queue_song_ids,
            "original_queue_song_ids": payload.original_queue_song_ids,
            "current_index": payload.current_index,
            "current_song_id": payload.current_song_id,
            "position_seconds": round(max(0.0, payload.position_seconds), 2),
            "shuffle": payload.shuffle,
            "repeat_mode": payload.repeat_mode,
            "context_playlist_id": payload.context_playlist_id,
            "context_name": payload.context_name,
            "cleared": payload.cleared,
            "updated_at": round(time.time() * 1000, 1),
        }
    )
    row = await session.get(Setting, PLAYBACK_STATE_SETTING_KEY)
    if row is None:
        session.add(Setting(key=PLAYBACK_STATE_SETTING_KEY, value=serialized))
    else:
        row.value = serialized
    await session.commit()
    return await get_playback_state(session)
