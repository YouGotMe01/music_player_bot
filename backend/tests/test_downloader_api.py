"""Integration tests for the /api/downloader REST endpoints."""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from tests.conftest import MockChannel, MockTelegramProvider


async def test_downloader_api_lifecycle(test_settings: Settings):
    tg = MockTelegramProvider()
    tg.add_channel(MockChannel(chat_id=-1001001, title="Music Dump"))

    app = create_app(settings=test_settings, telegram_provider=tg)
    async with app.router.lifespan_context(app):
        # Replace spotdl runner with a slow dummy so task remains inspectable & cancellable
        import asyncio
        from pathlib import Path

        class _SlowSpot:
            async def download(self, *_args, cancel_event=None, **_kwargs):
                for _ in range(40):
                    if cancel_event and cancel_event.is_set():
                        raise asyncio.CancelledError()
                    await asyncio.sleep(0.05)
                return [Path("unused.mp3")]

        app.state.download_manager.spotdl = _SlowSpot()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthenticated check
            unauth = await client.get("/api/downloader/tasks")
            assert unauth.status_code == 401

            await client.post(
                "/api/auth/login",
                json={"username": "testuser", "password": "secret123"},
            )

            create_resp = await client.post(
                "/api/downloader/tasks",
                json={
                    "source": "auto",
                    "query_or_url": "https://open.spotify.com/track/xyz",
                    "quality": "flac",
                },
            )
            assert create_resp.status_code == 202
            created = create_resp.json()
            gid = created["gid"]
            assert created["source"] == "spotify"

            list_resp = await client.get("/api/downloader/tasks")
            assert list_resp.status_code == 200
            items = list_resp.json()
            assert any(item["gid"] == gid for item in items)

            del_resp = await client.delete(f"/api/downloader/tasks/{gid}")
            assert del_resp.status_code == 200
            assert del_resp.json()["cancelled"] is True
