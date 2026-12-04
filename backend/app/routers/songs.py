"""Songs listing, metadata, search (FTS5 + partial), artwork, and HTTP Range streaming."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import build_fts5_match_query
from app.models import Song
from app.routers.deps import get_cache_manager, get_db, get_favorite_song_ids, song_to_out
from app.schemas import PaginatedSongsResponse, SongOut
from app.security import require_current_user
from app.services.cache import AudioCacheManager, CacheFullError
from app.services.metadata import guess_mime_type
from app.services.streaming import (
    RangeNotSatisfiableError,
    build_audio_stream_response,
    build_progressive_stream_response,
    parse_range_header,
)
from app.services.telegram_client import TelegramMessageNotFoundError, TelegramUnavailableError

router = APIRouter(tags=["songs"], dependencies=[Depends(require_current_user)])


@router.get("/api/songs", response_model=PaginatedSongsResponse)
async def list_songs(
    artist: Optional[str] = None,
    album: Optional[str] = None,
    include_unavailable: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    stmt = select(Song)
    count_stmt = select(func.count(Song.id))

    if not include_unavailable:
        stmt = stmt.where(Song.is_available.is_(True))
        count_stmt = count_stmt.where(Song.is_available.is_(True))
    if artist:
        stmt = stmt.where(Song.artist.ilike(f"%{artist}%"))
        count_stmt = count_stmt.where(Song.artist.ilike(f"%{artist}%"))
    if album:
        stmt = stmt.where(Song.album.ilike(f"%{album}%"))
        count_stmt = count_stmt.where(Song.album.ilike(f"%{album}%"))

    total = await session.scalar(count_stmt) or 0
    rows = (
        await session.execute(stmt.order_by(Song.title.asc(), Song.id.asc()).offset(offset).limit(limit))
    ).scalars().all()
    fav_ids = await get_favorite_song_ids(session, (s.id for s in rows))
    return PaginatedSongsResponse(
        items=[song_to_out(s, fav_ids) for s in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/api/search", response_model=PaginatedSongsResponse)
async def search_songs(
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    cleaned = q.strip()
    if not cleaned:
        return PaginatedSongsResponse(items=[], total=0, limit=limit, offset=offset)

    fts_query = build_fts5_match_query(cleaned)
    matched_ids: list[int] = []

    if fts_query:
        fts_rows = (
            await session.execute(
                text(
                    "SELECT s.id FROM songs s "
                    "JOIN songs_fts f ON s.id = f.rowid "
                    "WHERE songs_fts MATCH :q AND s.is_available = 1 "
                    "ORDER BY bm25(songs_fts), s.id DESC"
                ),
                {"q": fts_query},
            )
        ).scalars().all()
        matched_ids.extend(fts_rows)

    # Also support mid-word substring multi-word matching via case-insensitive LIKE
    words = [w for w in cleaned.split() if w]
    like_stmt = select(Song.id).where(Song.is_available.is_(True))
    for word in words[:6]:
        pattern = f"%{word}%"
        like_stmt = like_stmt.where(
            or_(
                Song.title.ilike(pattern),
                Song.artist.ilike(pattern),
                Song.album.ilike(pattern),
                Song.filename.ilike(pattern),
            )
        )
    like_rows = (await session.execute(like_stmt.order_by(Song.title.asc()))).scalars().all()

    seen = set(matched_ids)
    for sid in like_rows:
        if sid not in seen:
            matched_ids.append(sid)
            seen.add(sid)

    total = len(matched_ids)
    page_ids = matched_ids[offset : offset + limit]
    if not page_ids:
        return PaginatedSongsResponse(items=[], total=total, limit=limit, offset=offset)

    songs_by_id = {
        s.id: s
        for s in (await session.execute(select(Song).where(Song.id.in_(page_ids)))).scalars().all()
    }
    ordered_songs = [songs_by_id[sid] for sid in page_ids if sid in songs_by_id]
    fav_ids = await get_favorite_song_ids(session, (s.id for s in ordered_songs))

    return PaginatedSongsResponse(
        items=[song_to_out(s, fav_ids) for s in ordered_songs],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/api/search/suggestions", response_model=list[str])
async def search_suggestions(
    q: str = Query(default="", min_length=1, max_length=100),
    limit: int = Query(default=8, ge=1, le=20),
    session: AsyncSession = Depends(get_db),
):
    pattern = f"%{q.strip()}%"
    rows = (
        await session.execute(
            select(Song.title, Song.artist, Song.album)
            .where(
                Song.is_available.is_(True),
                or_(
                    Song.title.ilike(pattern),
                    Song.artist.ilike(pattern),
                    Song.album.ilike(pattern),
                ),
            )
            .limit(40)
        )
    ).all()

    q_lower = q.strip().lower()
    suggestions: list[str] = []
    seen: set[str] = set()
    for title, artist, album in rows:
        for candidate in (title, artist, album):
            if candidate and q_lower in candidate.lower() and candidate not in seen:
                if candidate not in ("Unknown Artist", "Unknown Album"):
                    suggestions.append(candidate)
                    seen.add(candidate)
                    if len(suggestions) >= limit:
                        return suggestions
    return suggestions


@router.get("/api/songs/{song_id}", response_model=SongOut)
async def get_song(song_id: int, session: AsyncSession = Depends(get_db)):
    song = await session.get(Song, song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")
    fav_ids = await get_favorite_song_ids(session, [song.id])
    return song_to_out(song, fav_ids)


@router.get("/api/songs/{song_id}/stream")
async def stream_song(
    song_id: int,
    request: Request,
    session: AsyncSession = Depends(get_db),
    cache_mgr: AudioCacheManager = Depends(get_cache_manager),
):
    song = await session.get(Song, song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")
    if not song.is_available:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Track is no longer available on Telegram",
        )

    mime_type = guess_mime_type(song.filename, song.mime_type)
    range_header = request.headers.get("range")

    try:
        cached_path, state = await cache_mgr.start_or_get_stream_handle(song)
        if cached_path is not None:
            return build_audio_stream_response(
                cache_mgr=cache_mgr,
                file_path=cached_path,
                mime_type=mime_type,
                range_header=range_header,
                filename=song.filename,
            )

        assert state is not None
        # Progressive streaming when exact file_size is known
        if song.file_size and song.file_size > 0:
            byte_range = parse_range_header(range_header, song.file_size)
            # Wait for the initial needed byte(s) so immediate Telegram errors return clean HTTP codes
            await cache_mgr.wait_for_offset(state, min(byte_range.start + 1, song.file_size))
            if state.done and state.final_path.exists():
                return build_audio_stream_response(
                    cache_mgr=cache_mgr,
                    file_path=state.final_path,
                    mime_type=mime_type,
                    range_header=range_header,
                    filename=song.filename,
                )
            return build_progressive_stream_response(
                cache_mgr=cache_mgr,
                state=state,
                byte_range=byte_range,
                mime_type=mime_type,
                filename=song.filename,
            )

        # Fallback when file_size is unknown
        cached_path = await cache_mgr.ensure_cached(song)
        return build_audio_stream_response(
            cache_mgr=cache_mgr,
            file_path=cached_path,
            mime_type=mime_type,
            range_header=range_header,
            filename=song.filename,
        )
    except TelegramMessageNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_410_GONE, detail=str(exc)) from exc
    except TelegramUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    except CacheFullError as exc:
        raise HTTPException(
            status_code=status.HTTP_507_INSUFFICIENT_STORAGE, detail=str(exc)
        ) from exc
    except RangeNotSatisfiableError as exc:
        raise HTTPException(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            detail="Requested byte range is out of bounds",
            headers={"Content-Range": f"bytes */{exc.file_size}"},
        ) from exc


@router.post("/api/songs/{song_id}/prefetch", status_code=status.HTTP_202_ACCEPTED)
async def prefetch_song(
    song_id: int,
    session: AsyncSession = Depends(get_db),
    cache_mgr: AudioCacheManager = Depends(get_cache_manager),
):
    song = await session.get(Song, song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")
    if not song.is_available:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Track is no longer available on Telegram",
        )
    state_label = await cache_mgr.trigger_prefetch(song)
    return {"song_id": song_id, "status": state_label}


@router.get("/api/songs/{song_id}/artwork")
async def get_song_artwork(
    song_id: int,
    session: AsyncSession = Depends(get_db),
    cache_mgr: AudioCacheManager = Depends(get_cache_manager),
):
    song = await session.get(Song, song_id)
    if song is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Song not found")

    art_path = await cache_mgr.get_artwork_path(song)
    if art_path is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artwork not available")

    return FileResponse(
        art_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )
