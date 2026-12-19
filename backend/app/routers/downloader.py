"""REST API endpoints for managing music download and Telegram upload tasks."""

from __future__ import annotations

from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.config import Settings, get_settings
from app.schemas import DownloadTaskCreateRequest, DownloadTaskOut
from app.security import require_current_user
from app.services.downloader.download_manager import DownloadManager, DownloadTask
from app.services.downloader.masstamilan import is_masstamilan_url
from app.services.downloader.spotify_downloader import is_spotify_url
from app.services.downloader.web_downloader import is_youtube_url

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
    """Queue a Spotify or Masstamilan download + Telegram channel upload task."""
    raw = payload.query_or_url.strip()
    source = payload.source
    if source == "auto":
        if is_masstamilan_url(raw):
            source = "masstamilan"
        elif is_youtube_url(raw):
            source = "web"
        elif is_spotify_url(raw):
            source = "spotify"
        else:
            source = "spotify"

    user_id = settings.admin_user_id or 0
    chat_id = settings.admin_user_id or 0
    task = await manager.enqueue(
        user_id=user_id,
        chat_id=chat_id,
        source=source,
        query_or_url=raw,
        quality=payload.quality,
        force=payload.force,
    )
    return _task_to_out(task)


@router.delete("/tasks/{gid}")
async def cancel_task(gid: str, manager: DownloadManager = Depends(get_download_manager)):
    """Cancel an active or queued download task by GID."""
    ok = await manager.cancel_task(gid)
    if not ok:
        raise HTTPException(status_code=404, detail="Active or queued task not found")
    return {"gid": gid, "cancelled": True}
