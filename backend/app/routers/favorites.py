"""Favorites endpoints."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Favorite, Song
from app.routers.deps import get_db, song_to_out
from app.schemas import SongOut
from app.security import require_current_user

router = APIRouter(
    prefix="/api/favorites",
    tags=["favorites"],
    dependencies=[Depends(require_current_user)],
)


@router.get("", response_model=list[SongOut])
async def list_favorites(session: AsyncSession = Depends(get_db)):
    rows = (
        await session.execute(
            select(Song)
            .join(Favorite, Favorite.song_id == Song.id)
            .order_by(Favorite.created_at.desc())
        )
    ).scalars().all()
    fav_ids = {s.id for s in rows}
    return [song_to_out(s, fav_ids) for s in rows]


@router.post("/{song_id}", response_model=SongOut, status_code=status.HTTP_201_CREATED)
async def add_favorite(song_id: int, session: AsyncSession = Depends(get_db)):
    song = await session.get(Song, song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")

    existing = await session.scalar(select(Favorite).where(Favorite.song_id == song_id))
    if existing is None:
        session.add(Favorite(song_id=song_id))
        await session.commit()

    return song_to_out(song, {song.id})


@router.delete("/{song_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_favorite(song_id: int, session: AsyncSession = Depends(get_db)):
    existing = await session.scalar(select(Favorite).where(Favorite.song_id == song_id))
    if existing is not None:
        await session.delete(existing)
        await session.commit()
