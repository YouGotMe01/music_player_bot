"""Integration tests for the /api/downloader REST endpoints."""

from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.services.downloader.masstamilan import (
    MassAlbum,
    MassSearchResult,
    MasstamilanBlockedError,
    MassTrack,
)
from app.services.downloader.web_downloader import WebAlbum, WebSearchResult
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


async def test_downloader_search_album_and_fallback(test_settings: Settings):
    tg = MockTelegramProvider()
    tg.add_channel(MockChannel(chat_id=-1001001, title="Music Dump"))

    sample_album = MassAlbum(
        title="Leo",
        url="https://www.masstamilan.dev/leo-2023-songs",
        year="2023",
        music_director="Anirudh Ravichander",
        starring="Vijay, Trisha",
        tracks=[
            MassTrack(
                title="Naa Ready",
                singers="Vijay, Anirudh",
                duration_text="04:08",
                url_320="https://www.masstamilan.dev/dl/naa-ready-320.mp3",
                url_128="https://www.masstamilan.dev/dl/naa-ready-128.mp3",
            ),
            MassTrack(
                title="Badass",
                singers="Anirudh Ravichander",
                duration_text="03:49",
                url_320="https://www.masstamilan.dev/dl/badass-320.mp3",
            ),
        ],
        zip_320_url="https://www.masstamilan.dev/dl/leo-320.zip",
    )

    class _FakeMass:
        base_url = "https://www.masstamilan.dev"

        def __init__(self):
            self.blocked = False

        async def search(self, query: str, limit: int = 8):
            if self.blocked:
                raise MasstamilanBlockedError("HTTP 403 Cloudflare")
            if "empty" in query:
                return []
            return [
                MassSearchResult(
                    title="Leo",
                    url="https://www.masstamilan.dev/leo-2023-songs",
                    subtitle="2023 • Anirudh Ravichander",
                    year="2023",
                    music_director="Anirudh Ravichander",
                )
            ][:limit]

        async def fetch_album(self, url: str):
            assert url == "https://www.masstamilan.dev/leo-2023-songs"
            return sample_album

    class _FakeWeb:
        async def search(self, query: str, limit: int = 8):
            return [
                WebSearchResult(
                    title=f"{query} (OST)",
                    kind="album",
                    target="MPREb_fake123",
                    artist="Anirudh Ravichander",
                    year="2023",
                    thumbnail_url="https://lh3.googleusercontent.com/cover.jpg",
                ),
                WebSearchResult(
                    title="Arabic Kuthu",
                    kind="song",
                    target="https://music.youtube.com/watch?v=abc123",
                    artist="Anirudh Ravichander",
                ),
            ][:limit]

        async def fetch_album(self, browse_id: str):
            assert browse_id == "MPREb_fake123"
            return WebAlbum(
                title="Leo (Original Motion Picture Soundtrack)",
                playlist_url="https://music.youtube.com/playlist?list=OLAK5uy_fake",
                artist="Anirudh Ravichander",
                year="2023",
                track_count=2,
                thumbnail_url="https://lh3.googleusercontent.com/cover.jpg",
                tracks=[
                    {
                        "title": "Naa Ready",
                        "singers": "Vijay, Anirudh",
                        "duration_text": "4:08",
                        "target_url": "https://music.youtube.com/watch?v=track1",
                    }
                ],
            )

        async def download(self, *_args, **_kwargs):
            import asyncio

            await asyncio.sleep(0.5)
            return []

    app = create_app(settings=test_settings, telegram_provider=tg)
    async with app.router.lifespan_context(app):
        fake_mass = _FakeMass()
        app.state.download_manager.masstamilan = fake_mass  # type: ignore[assignment]
        app.state.download_manager.web_downloader = _FakeWeb()  # type: ignore[assignment]

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post(
                "/api/auth/login",
                json={"username": "testuser", "password": "secret123"},
            )

            # 1. Auto search -> hits Masstamilan first
            res = await client.get("/api/downloader/search?q=Leo&source=auto")
            assert res.status_code == 200
            body = res.json()
            assert body["source_used"] == "masstamilan"
            assert body["items"][0]["title"] == "Leo"

            # 2. Inspect Masstamilan album -> caches MassAlbum & returns tracks + quality options
            alb = await client.get(
                "/api/downloader/album",
                params={"source": "masstamilan", "target": body["items"][0]["target"]},
            )
            assert alb.status_code == 200
            alb_json = alb.json()
            assert alb_json["title"] == "Leo"
            assert len(alb_json["tracks"]) == 2
            assert "zip" in alb_json["quality_options"]

            # 3. Masstamilan Cloudflare block in auto mode -> falls back to YouTube Music
            fake_mass.blocked = True
            fb = await client.get("/api/downloader/search?q=Leo&source=auto")
            assert fb.status_code == 200
            fb_json = fb.json()
            assert fb_json["source_used"] == "web"
            assert "Cloudflare" in (fb_json["fallback_reason"] or "")
            assert fb_json["items"][0]["kind"] == "album"
            assert fb_json["items"][1]["kind"] == "song"

            # 4. Inspect YouTube Music album
            web_alb = await client.get(
                "/api/downloader/album",
                params={"source": "web", "target": "MPREb_fake123"},
            )
            assert web_alb.status_code == 200
            web_alb_json = web_alb.json()
            assert web_alb_json["target_url"].startswith("https://music.youtube.com/playlist?list=")
            assert web_alb_json["tracks"][0]["title"] == "Naa Ready"

            # 5. Direct Spotify URL detection
            url_det = await client.get(
                "/api/downloader/search",
                params={"q": "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC"},
            )
            assert url_det.status_code == 200
            assert url_det.json()["detected_url_source"] == "spotify"

            # 6. Validation guards on task creation & queueing a web song
            bad_mass = await client.post(
                "/api/downloader/tasks",
                json={"source": "masstamilan", "query_or_url": "https://example.com/bad"},
            )
            assert bad_mass.status_code == 400

            empty_sel = await client.post(
                "/api/downloader/tasks",
                json={
                    "source": "masstamilan",
                    "query_or_url": "https://www.masstamilan.dev/leo-2023-songs",
                    "selected_indices": [],
                },
            )
            assert empty_sel.status_code == 400

            queued = await client.post(
                "/api/downloader/tasks",
                json={
                    "source": "web",
                    "query_or_url": "https://music.youtube.com/watch?v=abc123",
                    "title": "Arabic Kuthu",
                    "quality": "flac",
                    "selected_indices": None,
                },
            )
            assert queued.status_code == 202
            assert queued.json()["title"] == "Arabic Kuthu"
            await client.delete(f"/api/downloader/tasks/{queued.json()['gid']}")
