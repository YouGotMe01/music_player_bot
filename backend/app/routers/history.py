"""Playback history and recently played endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PlaybackHistory, Song
from app.routers.deps import get_db, get_favorite_song_ids, song_to_out
from app.schemas import HistoryCreateRequest, HistoryEntryOut
from app.security import require_current_user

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
