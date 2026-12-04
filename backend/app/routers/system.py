"""System health, Telegram status, and cache management endpoints."""

from dataclasses import asdict

from fastapi import APIRouter, Depends

from app.config import Settings, get_settings
from app.routers.deps import get_cache_manager, get_indexer, get_telegram
from app.schemas import (
    CacheStatsOut,
    ChannelStatusOut,
    SyncProgressResponse,
    SystemStatusOut,
)
from app.security import require_current_user
from app.services.cache import AudioCacheManager
from app.services.indexer import ChannelIndexer
from app.services.telegram_client import TelegramProvider

router = APIRouter(prefix="/api", tags=["system"])


@router.api_route("/health", methods=["GET", "HEAD"])
async def health_check():
    """Lightweight unauthenticated health endpoint for Docker, proxies, and keepalive pings."""
    return {"status": "ok"}


@router.get(
    "/system/status",
    response_model=SystemStatusOut,
    dependencies=[Depends(require_current_user)],
)
async def system_status(
    settings: Settings = Depends(get_settings),
    telegram: TelegramProvider = Depends(get_telegram),
    indexer: ChannelIndexer = Depends(get_indexer),
    cache_mgr: AudioCacheManager = Depends(get_cache_manager),
):
    tg_status = await telegram.get_status(settings.parsed_channel_ids)
    sync_meta = await indexer.get_last_sync_info()
    cache_stats = await cache_mgr.get_stats()

    return SystemStatusOut(
        app_version=settings.app_version,
        telegram_configured=tg_status.configured,
        telegram_connected=tg_status.connected,
        telegram_mode=tg_status.mode,
        telegram_account=tg_status.account_name,
        telegram_username=tg_status.username,
        telegram_error=tg_status.last_error,
        channels=[
            ChannelStatusOut(
                chat_id=c.chat_id,
                title=c.title,
                username=c.username,
                accessible=c.accessible,
                error=c.error,
            )
            for c in tg_status.channels
        ],
        last_sync_at=sync_meta["last_sync_at"],
        last_sync_status=sync_meta["last_sync_status"],
        sync_progress=SyncProgressResponse(**indexer.progress.to_dict()),
        cache=CacheStatsOut(**asdict(cache_stats)),
    )


@router.get(
    "/system/cache",
    response_model=CacheStatsOut,
    dependencies=[Depends(require_current_user)],
)
async def get_cache_stats(cache_mgr: AudioCacheManager = Depends(get_cache_manager)):
    stats = await cache_mgr.get_stats()
    return CacheStatsOut(**asdict(stats))


@router.delete(
    "/system/cache",
    dependencies=[Depends(require_current_user)],
)
async def clear_cache(cache_mgr: AudioCacheManager = Depends(get_cache_manager)):
    removed = await cache_mgr.clear_cache()
    stats = await cache_mgr.get_stats()
    return {
        "removed_files": removed,
        "cache": CacheStatsOut(**asdict(stats)),
    }
