"""REST API endpoints for managing music download and Telegram upload tasks."""

from __future__ import annotations

from typing import List, Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.config import Settings, get_settings
from app.schemas import (
    DownloaderAlbumDetailOut,
    DownloaderSearchItemOut,
    DownloaderSearchResponse,
    DownloaderTrackOut,
    DownloadTaskCreateRequest,
    DownloadTaskOut,
)
from app.security import require_current_user
from app.services.downloader.download_manager import DownloadManager, DownloadTask
from app.services.downloader.masstamilan import (
    MasstamilanBlockedError,
    is_masstamilan_url,
)
from app.services.downloader.spotify_downloader import is_spotify_url
from app.services.downloader.web_downloader import WebDownloadError, is_youtube_url

router = APIRouter(
    prefix="/api/downloader",
    tags=["downloader"],
    dependencies=[Depends(require_current_user)],
)


def get_download_manager(request: Request) -> DownloadManager:
    return request.app.state.download_manager


def _task_to_out(t: DownloadTask) -> DownloadTaskOut:
    return DownloadTaskOut(
        gid=t.gid,
        source=t.source,
        query_or_url=t.query_or_url,
        title=t.title,
        quality=t.quality,
        status=t.status,
        stage=t.stage,
        progress_pct=round(t.progress_pct, 2),
        downloaded_bytes=t.downloaded_bytes,
        total_bytes=t.total_bytes,
        speed_bps=round(t.speed_bps, 2),
        eta_seconds=t.eta_seconds,
        current_track_name=t.current_track_name,
        current_track_idx=t.current_track_idx,
        total_tracks=t.total_tracks,
        uploaded_tracks=t.uploaded_tracks,
        skipped_duplicates=t.skipped_duplicates,
        failed_tracks=t.failed_tracks,
        error_message=t.error_message,
        created_at=t.created_at,
        finished_at=t.finished_at,
    )


def _is_valid_mass_target(target: str, base_url: str) -> bool:
    if is_masstamilan_url(target):
        return True
    parsed = urlparse(target.strip())
    base_host = urlparse(base_url).netloc.lower()
    return (
        parsed.scheme in ("http", "https")
        and bool(base_host)
        and parsed.netloc.lower() == base_host
    )


def _map_web_results(items) -> List[DownloaderSearchItemOut]:
    return [
        DownloaderSearchItemOut(
            source="web",
            kind="album" if item.kind == "album" else "song",
            title=item.title,
            subtitle=item.subtitle,
            target=item.target,
            artist=item.artist,
            year=item.year,
            thumbnail_url=item.thumbnail_url,
        )
        for item in items
    ]


@router.get("/search", response_model=DownloaderSearchResponse)
async def search_remote_music(
    q: str = Query(..., min_length=1, max_length=500),
    source: Literal["auto", "masstamilan", "web"] = Query(default="auto"),
    limit: int = Query(default=8, ge=1, le=20),
    manager: DownloadManager = Depends(get_download_manager),
):
    """Search Masstamilan and/or YouTube Music, or detect direct music URLs (mirrors TG bot /search)."""
    query_text = q.strip()
    if not query_text:
        raise HTTPException(status_code=400, detail="Search query cannot be blank.")

    if is_spotify_url(query_text):
        return DownloaderSearchResponse(
            query=query_text,
            source_used="url",
            detected_url_source="spotify",
        )
    if is_youtube_url(query_text):
        return DownloaderSearchResponse(
            query=query_text,
            source_used="url",
            detected_url_source="web",
        )
    if _is_valid_mass_target(query_text, manager.masstamilan.base_url):
        return DownloaderSearchResponse(
            query=query_text,
            source_used="url",
            detected_url_source="masstamilan",
        )

    if source == "web":
        try:
            web_items = await manager.web_downloader.search(query_text, limit=limit)
        except WebDownloadError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return DownloaderSearchResponse(
            query=query_text,
            source_used="web",
            items=_map_web_results(web_items),
        )

    if source == "masstamilan":
        try:
            mass_items = await manager.masstamilan.search(query_text, limit=limit)
        except MasstamilanBlockedError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Masstamilan search failed: {exc}") from exc
        return DownloaderSearchResponse(
            query=query_text,
            source_used="masstamilan",
            items=[
                DownloaderSearchItemOut(
                    source="masstamilan",
                    kind="album",
                    title=item.title,
                    subtitle=item.subtitle,
                    target=item.url,
                    year=item.year,
                    music_director=item.music_director,
                )
                for item in mass_items
            ],
        )

    # source == "auto": Masstamilan first, automatically falling back to YouTube Music
    fallback_reason = None
    try:
        mass_items = await manager.masstamilan.search(query_text, limit=limit)
    except MasstamilanBlockedError:
        mass_items = []
        fallback_reason = (
            "Masstamilan.dev is Cloudflare-protected (HTTP 403); showing YouTube Music results instead."
        )
    except Exception as exc:
        mass_items = []
        fallback_reason = f"Masstamilan unavailable ({exc}); showing YouTube Music results instead."

    if mass_items:
        return DownloaderSearchResponse(
            query=query_text,
            source_used="masstamilan",
            items=[
                DownloaderSearchItemOut(
                    source="masstamilan",
                    kind="album",
                    title=item.title,
                    subtitle=item.subtitle,
                    target=item.url,
                    year=item.year,
                    music_director=item.music_director,
                )
                for item in mass_items
            ],
        )

    if fallback_reason is None:
        fallback_reason = (
            f'No Masstamilan matches found for "{query_text}"; showing YouTube Music results.'
        )

    try:
        web_items = await manager.web_downloader.search(query_text, limit=limit)
    except WebDownloadError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return DownloaderSearchResponse(
        query=query_text,
        source_used="web",
        fallback_reason=fallback_reason,
        items=_map_web_results(web_items),
    )


@router.get("/album", response_model=DownloaderAlbumDetailOut)
async def get_remote_album_detail(
    source: Literal["masstamilan", "web"] = Query(...),
    target: str = Query(..., min_length=1, max_length=1000),
    manager: DownloadManager = Depends(get_download_manager),
):
    """Fetch tracklist, metadata, and download options for a Masstamilan or YouTube Music album."""
    clean_target = target.strip()
    if source == "masstamilan":
        if not _is_valid_mass_target(clean_target, manager.masstamilan.base_url):
            raise HTTPException(status_code=400, detail="Invalid Masstamilan album URL.")
        try:
            album = await manager.masstamilan.fetch_album(clean_target)
        except MasstamilanBlockedError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to fetch Masstamilan album: {exc}") from exc

        manager.cache_mass_album(album.url, album)
        if clean_target != album.url:
            manager.cache_mass_album(clean_target, album)

        quality_opts: List[str] = []
        if album.tracks:
            quality_opts.extend(["320", "128"])
        if album.zip_320_url:
            quality_opts.append("zip")
        if album.zip_128_url:
            quality_opts.append("zip128")

        return DownloaderAlbumDetailOut(
            source="masstamilan",
            title=album.title,
            target_url=album.url,
            artist=album.music_director or "",
            year=album.year,
            music_director=album.music_director,
            starring=album.starring,
            cover_url=album.cover_url,
            track_count=len(album.tracks),
            tracks=[
                DownloaderTrackOut(
                    index=idx,
                    title=tr.title,
                    singers=tr.singers,
                    duration_text=tr.duration_text,
                    has_320=bool(tr.url_320),
                    has_128=bool(tr.url_128),
                )
                for idx, tr in enumerate(album.tracks)
            ],
            has_zip_320=bool(album.zip_320_url),
            has_zip_128=bool(album.zip_128_url),
            quality_options=quality_opts,
        )

    try:
        web_album = await manager.web_downloader.fetch_album(clean_target)
    except WebDownloadError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to fetch YouTube Music album: {exc}") from exc

    tracks = [
        DownloaderTrackOut(
            index=idx,
            title=str(t.get("title") or f"Track {idx + 1}"),
            singers=str(t.get("singers") or web_album.artist or ""),
            duration_text=str(t.get("duration_text") or ""),
            target_url=t.get("target_url"),
        )
        for idx, t in enumerate(web_album.tracks or [])
    ]
    return DownloaderAlbumDetailOut(
        source="web",
        title=web_album.title,
        target_url=web_album.playlist_url,
        artist=web_album.artist,
        year=web_album.year,
        cover_url=web_album.thumbnail_url,
        track_count=web_album.track_count or len(tracks),
        tracks=tracks,
        quality_options=["flac", "320", "128"],
    )


@router.get("/tasks", response_model=List[DownloadTaskOut])
async def list_tasks(manager: DownloadManager = Depends(get_download_manager)):
    """Return active in-memory tasks plus recent persisted history not in memory."""
    active_and_mem = manager.list_all_tasks()
    mem_gids = {t.gid for t in active_and_mem}
    out = [_task_to_out(t) for t in active_and_mem]

    for job in await manager.get_recent_jobs(limit=20):
        if job.gid in mem_gids:
            continue
        out.append(
            DownloadTaskOut(
                gid=job.gid,
                source=job.source,
                query_or_url=job.query_or_url,
                title=job.title,
                quality=job.quality,
                status=job.status,
                stage=job.status.capitalize(),
                progress_pct=100.0 if job.status == "completed" else 0.0,
                total_tracks=job.total_tracks,
                uploaded_tracks=job.uploaded_tracks,
                skipped_duplicates=job.skipped_duplicates,
                failed_tracks=job.failed_tracks,
                error_message=job.error_message,
                created_at=job.created_at,
                finished_at=job.finished_at,
            )
        )
    return out


@router.post("/tasks", response_model=DownloadTaskOut, status_code=status.HTTP_202_ACCEPTED)
async def create_task(
    payload: DownloadTaskCreateRequest,
    settings: Settings = Depends(get_settings),
    manager: DownloadManager = Depends(get_download_manager),
):
    """Queue a Spotify, YouTube Music, or Masstamilan download + Telegram channel upload task."""
    raw = payload.query_or_url.strip()
    source = payload.source
    if source == "auto":
        if _is_valid_mass_target(raw, manager.masstamilan.base_url):
            source = "masstamilan"
        elif is_youtube_url(raw):
            source = "web"
        elif is_spotify_url(raw):
            source = "spotify"
        else:
            source = "spotify"

    if source == "masstamilan" and not _is_valid_mass_target(raw, manager.masstamilan.base_url):
        raise HTTPException(status_code=400, detail="Invalid Masstamilan album URL.")

    if payload.selected_indices is not None and len(payload.selected_indices) == 0:
        raise HTTPException(status_code=400, detail="Select at least one track to download.")

    preloaded_album = manager.get_cached_mass_album(raw) if source == "masstamilan" else None
    user_id = settings.admin_user_id or 0
    chat_id = settings.admin_user_id or 0
    task = await manager.enqueue(
        user_id=user_id,
        chat_id=chat_id,
        source=source,
        query_or_url=raw,
        title=payload.title,
        quality=payload.quality,
        force=payload.force,
        preloaded_album=preloaded_album,
        selected_indices=payload.selected_indices,
    )
    return _task_to_out(task)


@router.delete("/tasks/{gid}")
async def cancel_task(gid: str, manager: DownloadManager = Depends(get_download_manager)):
    """Cancel an active or queued download task by GID."""
    ok = await manager.cancel_task(gid)
    if not ok:
        raise HTTPException(status_code=404, detail="Active or queued task not found")
    return {"gid": gid, "cancelled": True}
