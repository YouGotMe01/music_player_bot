"""FastAPI application factory, lifecycle management, CORS, and static SPA serving."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import logging
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.database import create_engine_and_sessionmaker, init_db
from app.routers import auth, downloader, favorites, history, library, playlists, songs, system
from app.security import LoginRateLimiter, SessionTokenManager
from app.services.auto_playlists import enrich_cached_songs_and_sync_composers
from app.services.cache import AudioCacheManager
from app.services.composer_images import backfill_composer_covers
from app.services.downloader.bot_handlers import register_downloader_handlers
from app.services.downloader.download_manager import DownloadManager
from app.services.indexer import ChannelIndexer
from app.services.telegram_client import PyroforkTelegramClient, TelegramProvider


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logging.getLogger("pyrogram").setLevel(logging.WARNING)


def create_app(
    settings: Optional[Settings] = None,
    telegram_provider: Optional[TelegramProvider] = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    _configure_logging(app_settings.log_level)
    logger = logging.getLogger(__name__)

    engine, session_factory = create_engine_and_sessionmaker(app_settings.async_database_url)
    tg_client: TelegramProvider = telegram_provider or PyroforkTelegramClient(app_settings)
    bg_cover_task: Optional[asyncio.Task] = None

    def schedule_composer_cover_backfill() -> None:
        nonlocal bg_cover_task
        if bg_cover_task is not None and not bg_cover_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        bg_cover_task = loop.create_task(
            backfill_composer_covers(session_factory, app_settings.artwork_dir_path.resolve())
        )

    indexer = ChannelIndexer(
        app_settings,
        session_factory,
        tg_client,
        on_composers_synced=schedule_composer_cover_backfill if telegram_provider is None else None,
    )
    if hasattr(tg_client, "set_on_peer_discovered"):
        tg_client.set_on_peer_discovered(
            lambda: asyncio.create_task(indexer.sync_all(full_rescan=False))
        )
    cache_manager = AudioCacheManager(app_settings, session_factory, tg_client)
    download_manager = DownloadManager(app_settings, session_factory, tg_client, indexer)
    if hasattr(tg_client, "set_bot_registrar"):
        register_downloader_handlers(tg_client, download_manager, app_settings)
    token_manager = SessionTokenManager(
        secret_key=app_settings.app_secret_key,
        max_age_seconds=app_settings.session_expire_hours * 3600,
    )
    rate_limiter = LoginRateLimiter(
        max_attempts=app_settings.login_rate_limit_attempts,
        window_seconds=app_settings.login_rate_limit_window_seconds,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        await init_db(engine)
        await enrich_cached_songs_and_sync_composers(
            session_factory,
            app_settings.cache_dir_path.resolve(),
            app_settings.artwork_dir_path.resolve(),
            refresh_wikipedia=False,
        )
        bg_wiki_refresh_task = asyncio.create_task(
            enrich_cached_songs_and_sync_composers(
                session_factory,
                app_settings.cache_dir_path.resolve(),
                app_settings.artwork_dir_path.resolve(),
                refresh_wikipedia=True,
                fetch_composer_covers=telegram_provider is None,
            )
        )
        await tg_client.start()

        bg_sync_task: Optional[asyncio.Task] = None
        bg_keepalive_task: Optional[asyncio.Task] = None

        async def _periodic_sync_loop():
            # Initial incremental sync (only scans messages after last_msg_id)
            if tg_client_connected():
                await indexer.sync_all(full_rescan=False)
            interval = app_settings.sync_interval_minutes * 60
            while True:
                await asyncio.sleep(interval)
                if tg_client_connected():
                    await indexer.sync_all(full_rescan=False)

        async def _keepalive_ping_loop(target_url: str, interval_minutes: int):
            import httpx

            interval_sec = interval_minutes * 60
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as http:
                while True:
                    await asyncio.sleep(interval_sec)
                    try:
                        resp = await http.get(target_url)
                        logger.debug("Keepalive ping %s -> %s", target_url, resp.status_code)
                    except Exception as exc:
                        logger.warning("Keepalive ping to %s failed: %s", target_url, exc)

        def tg_client_connected() -> bool:
            return bool(getattr(tg_client, "_connected", False) or getattr(tg_client, "connected", False))

        if app_settings.parsed_channel_ids and app_settings.sync_interval_minutes > 0:
            bg_sync_task = asyncio.create_task(_periodic_sync_loop())

        keepalive_target = app_settings.resolved_keepalive_url
        if keepalive_target and app_settings.keepalive_interval_minutes > 0:
            bg_keepalive_task = asyncio.create_task(
                _keepalive_ping_loop(keepalive_target, app_settings.keepalive_interval_minutes)
            )
            logger.info(
                "Keepalive self-ping enabled every %d min -> %s",
                app_settings.keepalive_interval_minutes,
                keepalive_target,
            )

        logger.info("Isaimini Music Hosting API ready (v%s)", app_settings.app_version)
        try:
            yield
        finally:
            for task in (bg_sync_task, bg_keepalive_task, bg_wiki_refresh_task, bg_cover_task):
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            await download_manager.shutdown()
            await tg_client.stop()
            await engine.dispose()

    app = FastAPI(
        title="Isaimini Music Hosting API",
        version=app_settings.app_version,
        description="Self-hosted personal music streaming API backed by private Telegram channels.",
        lifespan=lifespan,
    )

    app.dependency_overrides[get_settings] = lambda: app_settings
    app.state.settings = app_settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.telegram = tg_client
    app.state.indexer = indexer
    app.state.cache_manager = cache_manager
    app.state.download_manager = download_manager
    app.state.token_manager = token_manager
    app.state.rate_limiter = rate_limiter

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.parsed_cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    app.include_router(auth.router)
    app.include_router(library.router)
    app.include_router(songs.router)
    app.include_router(playlists.router)
    app.include_router(favorites.router)
    app.include_router(history.router)
    app.include_router(system.router)
    app.include_router(downloader.router)

    # Optional built frontend static file serving (for unified Docker image)
    dist_dir = Path(app_settings.frontend_dist_dir) if app_settings.frontend_dist_dir else None
    if dist_dir and dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = (dist_dir / full_path).resolve()
            if candidate.is_file() and str(candidate).startswith(str(dist_dir.resolve())):
                return FileResponse(candidate)
            return FileResponse(
                dist_dir / "index.html",
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

    return app


app = create_app()
