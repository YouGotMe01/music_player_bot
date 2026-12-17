"""Shared FastAPI route dependencies and ORM-to-schema helpers."""

from __future__ import annotations

from typing import Iterable, Set

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Favorite, Song
from app.schemas import SongOut
from app.services.cache import AudioCacheManager
from app.services.indexer import ChannelIndexer
from app.services.telegram_client import TelegramProvider


async def get_db(request: Request):
    session_factory = request.app.state.session_factory
    async with session_factory() as session:
        yield session


def get_indexer(request: Request) -> ChannelIndexer:
    return request.app.state.indexer


def get_cache_manager(request: Request) -> AudioCacheManager:
    return request.app.state.cache_manager


def get_telegram(request: Request) -> TelegramProvider:
    return request.app.state.telegram


async def get_favorite_song_ids(
    session: AsyncSession, song_ids: Iterable[int]
) -> Set[int]:
    ids = list(song_ids)
    if not ids:
        return set()
    res = await session.execute(
        select(Favorite.song_id).where(Favorite.song_id.in_(ids))
    )
    return set(res.scalars().all())


def song_to_out(song: Song, favorite_ids: Set[int]) -> SongOut:
    return SongOut(
        id=song.id,
        telegram_chat_id=song.telegram_chat_id,
        telegram_message_id=song.telegram_message_id,
        filename=song.filename,
        title=song.title,
        artist=song.artist,
        album=song.album,
        composer=song.composer,
        duration=song.duration,
        file_size=song.file_size,
        mime_type=song.mime_type,
        audio_codec=song.audio_codec,
        has_artwork=bool(song.artwork_reference),
        indexed_at=song.indexed_at,
        is_available=song.is_available,
        is_favorite=song.id in favorite_ids,
    )
