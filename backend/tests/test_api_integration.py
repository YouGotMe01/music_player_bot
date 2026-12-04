"""System status, library stats, pagination, and cache API integration tests."""

from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.services.telegram_client import TelegramMediaInfo
from tests.conftest import MockChannel, MockTelegramProvider


async def test_library_pagination_stats_and_system_endpoints(test_settings: Settings):
    tg = MockTelegramProvider()
    messages = {
        i: TelegramMediaInfo(
            message_id=i,
            chat_id=-1001001,
            is_audio=True,
            file_id=f"fid_{i}",
            file_unique_id=f"uid_{i}",
            file_name=f"Artist {i:02d} - Track {i:02d}.mp3",
            duration=180,
            file_size=1024 * 1024,
            mime_type="audio/mpeg",
        )
        for i in range(1, 8)
    }
    tg.add_channel(MockChannel(chat_id=-1001001, title="Main Channel", messages=messages))

    app = create_app(settings=test_settings, telegram_provider=tg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post(
                "/api/auth/login",
                json={"username": "testuser", "password": "secret123"},
            )
            await client.post("/api/library/sync?wait=true", json={"full_rescan": False})

            page1 = (await client.get("/api/library?sort=title&limit=3&offset=0")).json()
            assert page1["total"] == 7
            assert len(page1["items"]) == 3

            page2 = (await client.get("/api/library?sort=title&limit=3&offset=3")).json()
            assert len(page2["items"]) == 3
            assert page1["items"][0]["id"] != page2["items"][0]["id"]

            recent = (await client.get("/api/library/recently-added?limit=4")).json()
            assert len(recent) == 4

            rand_subset = (
                await client.get("/api/library/random?limit=5&exclude_ids=1,2,3&last_song_id=3")
            ).json()
            assert len(rand_subset) == 4
            assert {s["id"] for s in rand_subset}.isdisjoint({1, 2, 3})

            # When all IDs are excluded, falls back avoiding last_song_id
            rand_wrap = (
                await client.get("/api/library/random?limit=3&exclude_ids=1,2,3,4,5,6,7&last_song_id=7")
            ).json()
            assert len(rand_wrap) == 3
            assert all(s["id"] != 7 for s in rand_wrap)

            stats = (await client.get("/api/library/stats")).json()
            assert stats["available_songs"] == 7
            assert stats["total_duration_seconds"] == 7 * 180

            sys_status = (await client.get("/api/system/status")).json()
            assert sys_status["telegram_connected"] is True
            assert sys_status["channels"][0]["title"] == "Main Channel"

            cache_del = (await client.delete("/api/system/cache")).json()
            assert cache_del["removed_files"] == 0
