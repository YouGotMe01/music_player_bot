"""Songs listing, metadata, search (FTS5 + partial), artwork, and HTTP Range streaming."""

from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import build_fts5_match_query
from app.models import Song
from app.routers.deps import get_cache_manager, get_db, get_favorite_song_ids, song_to_out
from app.schemas import AlbumDetailOut, AlbumOut, PaginatedSongsResponse, SongOut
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
                Song.composer.ilike(pattern),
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
            select(Song.title, Song.artist, Song.album, Song.composer)
            .where(
                Song.is_available.is_(True),
                or_(
                    Song.title.ilike(pattern),
                    Song.artist.ilike(pattern),
                    Song.album.ilike(pattern),
                    Song.composer.ilike(pattern),
                ),
            )
            .limit(40)
        )
    ).all()

    q_lower = q.strip().lower()
    suggestions: list[str] = []
    seen: set[str] = set()
    for title, artist, album, composer in rows:
        for candidate in (title, artist, album, composer):
            if candidate and q_lower in candidate.lower() and candidate not in seen:
                if candidate not in ("Unknown Artist", "Unknown Album", "Unknown Composer"):
                    suggestions.append(candidate)
                    seen.add(candidate)
                    if len(suggestions) >= limit:
                        return suggestions
    return suggestions


def _album_subtitle(composers: list[str], artists: list[str]) -> str:
    unique_composers = [c for c in dict.fromkeys(composers) if c]
    if unique_composers:
        return ", ".join(unique_composers[:2])
    unique_artists = [
        a for a in dict.fromkeys(artists) if a and a.casefold() != "unknown artist"
    ]
    return ", ".join(unique_artists[:2]) if unique_artists else "Unknown Artist"


@router.get("/api/albums", response_model=list[AlbumOut])
async def list_albums(
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=40, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: AsyncSession = Depends(get_db),
):
    """Group available tracks by movie / album name with optional search across album, composer, and artist."""
    rows = (
        await session.execute(
            select(
                Song.id,
                Song.album,
                Song.artist,
                Song.composer,
                Song.duration,
                Song.artwork_reference,
            )
            .where(Song.is_available.is_(True))
            .order_by(Song.id.asc())
        )
    ).all()

    cleaned_q = q.strip().casefold()
    words = [w for w in cleaned_q.split() if w]
    include_unknown = "unknown" in words

    grouped: dict[str, dict] = {}
    for song_id, album, artist, composer, duration, artwork_ref in rows:
        name = (album or "").strip()
        if not name:
            continue
        key = name.casefold()
        if key == "unknown album" and not include_unknown:
            continue
        bucket = grouped.get(key)
        if bucket is None:
            bucket = {
                "name": name,
                "composers": [],
                "artists": [],
                "song_count": 0,
                "total_duration": 0,
                "cover_song_id": None,
                "latest_song_id": song_id,
            }
            grouped[key] = bucket
        bucket["song_count"] += 1
        bucket["total_duration"] += int(duration or 0)
        bucket["latest_song_id"] = max(bucket["latest_song_id"], song_id)
        if composer:
            bucket["composers"].append(composer)
        if artist:
            bucket["artists"].append(artist)
        if bucket["cover_song_id"] is None and artwork_ref:
            bucket["cover_song_id"] = song_id

    albums: list[tuple[tuple, AlbumOut]] = []
    for bucket in grouped.values():
        subtitle = _album_subtitle(bucket["composers"], bucket["artists"])
        if words:
            haystack = " ".join(
                [bucket["name"], *bucket["composers"], *bucket["artists"]]
            ).casefold()
            if not all(w in haystack for w in words):
                continue
            name_match = 0 if all(w in bucket["name"].casefold() for w in words) else 1
        else:
            name_match = 0

        sort_key = (
            name_match,
            0 if bucket["cover_song_id"] is not None else 1,
            -bucket["song_count"],
            -bucket["latest_song_id"],
            bucket["name"].casefold(),
        )
        albums.append(
            (
                sort_key,
                AlbumOut(
                    name=bucket["name"],
                    subtitle=subtitle,
                    song_count=bucket["song_count"],
                    total_duration_seconds=bucket["total_duration"],
                    cover_song_id=bucket["cover_song_id"],
                ),
            )
        )

    albums.sort(key=lambda item: item[0])
    return [item[1] for item in albums[offset : offset + limit]]


@router.get("/api/albums/detail", response_model=AlbumDetailOut)
async def get_album_detail(
    name: str = Query(min_length=1, max_length=512),
    session: AsyncSession = Depends(get_db),
):
    """Return all available songs belonging to a movie / album name."""
    target = name.strip().lower()
    rows = (
        await session.execute(
            select(Song)
            .where(
                Song.is_available.is_(True),
                func.lower(func.trim(Song.album)) == target,
            )
            .order_by(Song.id.asc())
        )
    ).scalars().all()
    if not rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Album not found")

    fav_ids = await get_favorite_song_ids(session, (s.id for s in rows))
    cover_song_id = next((s.id for s in rows if s.artwork_reference), None)
    subtitle = _album_subtitle(
        [s.composer for s in rows if s.composer],
        [s.artist for s in rows if s.artist],
    )
    return AlbumDetailOut(
        name=rows[0].album.strip() or name.strip(),
        subtitle=subtitle,
        song_count=len(rows),
        total_duration_seconds=sum(int(s.duration or 0) for s in rows),
        cover_song_id=cover_song_id,
        songs=[song_to_out(s, fav_ids) for s in rows],
    )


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
    compat: Optional[Literal["mp3"]] = Query(default=None),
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
        if compat == "mp3":
            compat_path = await cache_mgr.ensure_compat_mp3_cached(song)
            compat_name = f"{Path(song.filename).stem}.mp3"
            return build_audio_stream_response(
                cache_mgr=cache_mgr,
                file_path=compat_path,
                mime_type="audio/mpeg",
                range_header=range_header,
                filename=compat_name,
            )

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
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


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
