"""Integration tests for playlists, favorites, playback history, search, and persistence."""

from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.services.telegram_client import TelegramMediaInfo
from tests.conftest import MockChannel, MockTelegramProvider


async def _seed_songs(client: AsyncClient):
    r_sync = await client.post("/api/library/sync?wait=true", json={"full_rescan": False})
    assert r_sync.status_code == 200


async def test_playlists_favorites_history_search_and_restart_persistence(test_settings: Settings):
    tg = MockTelegramProvider()
    tg.add_channel(
        MockChannel(
            chat_id=-1001001,
            title="Vault",
            messages={
                1: TelegramMediaInfo(
                    message_id=1,
                    chat_id=-1001001,
                    is_audio=True,
                    file_id="f1",
                    file_unique_id="u1",
                    file_name="Daft Punk - Discovery - One More Time.mp3",
                    duration=320,
                    file_size=5000,
                    mime_type="audio/mpeg",
                ),
                2: TelegramMediaInfo(
                    message_id=2,
                    chat_id=-1001001,
                    is_audio=True,
                    file_id="f2",
                    file_unique_id="u2",
                    file_name="Justice - Genesis.mp3",
                    duration=234,
                    file_size=4000,
                    mime_type="audio/mpeg",
                ),
                3: TelegramMediaInfo(
                    message_id=3,
                    chat_id=-1001001,
                    is_audio=True,
                    file_id="f3",
                    file_unique_id="u3",
                    file_name="Kavinsky - Nightcall.mp3",
                    duration=258,
                    file_size=4200,
                    mime_type="audio/mpeg",
                ),
            },
        )
    )

    app1 = create_app(settings=test_settings, telegram_provider=tg)
    async with app1.router.lifespan_context(app1):
        async with AsyncClient(transport=ASGITransport(app=app1), base_url="http://test") as c:
            await c.post("/api/auth/login", json={"username": "testuser", "password": "secret123"})
            await _seed_songs(c)

            assert meta_res := (await c.get("/api/albums?q=Discovery")).json()
            assert len(meta_res) == 1
            assert meta_res[0]["name"] == "Discovery"
            assert meta_res[0]["song_count"] == 1

            album_detail = (await c.get("/api/albums/detail?name=Discovery")).json()
            assert album_detail["name"] == "Discovery"
            assert album_detail["songs"][0]["title"] == "One More Time"

            # Search partial + multi-word + suggestions
            s_res = await c.get("/api/search?q=daft%20time")
            assert s_res.status_code == 200
            assert s_res.json()["total"] == 1
            assert s_res.json()["items"][0]["title"] == "One More Time"

            # Substring mid-word search
            s_mid = await c.get("/api/search?q=ghtcal")
            assert s_mid.status_code == 200
            assert s_mid.json()["total"] == 1

            sugg = await c.get("/api/search/suggestions?q=kav")
            assert sugg.status_code == 200
            assert "Kavinsky" in sugg.json()

            # Playlist CRUD + add/reorder/duplicate/remove
            pl = (
                await c.post(
                    "/api/playlists",
                    json={"name": "Night Drive", "description": "Synthwave"},
                )
            ).json()
            pid = pl["id"]

            await c.post(f"/api/playlists/{pid}/songs", json={"song_id": 1})
            await c.post(f"/api/playlists/{pid}/songs", json={"song_id": 2})
            await c.post(f"/api/playlists/{pid}/songs", json={"song_id": 3})

            # Reorder [3, 1, 2]
            reordered = (
                await c.put(f"/api/playlists/{pid}/reorder", json={"song_ids": [3, 1, 2]})
            ).json()
            assert [s["id"] for s in reordered["songs"]] == [3, 1, 2]

            # Rename & duplicate
            renamed = (
                await c.patch(f"/api/playlists/{pid}", json={"name": "Late Night Drive"})
            ).json()
            assert renamed["name"] == "Late Night Drive"

            dup = (await c.post(f"/api/playlists/{pid}/duplicate")).json()
            assert dup["name"] == "Late Night Drive (Copy)"
            assert dup["song_count"] == 3

            # Remove song 1 from original playlist
            after_rem = (await c.delete(f"/api/playlists/{pid}/songs/1")).json()
            assert [s["id"] for s in after_rem["songs"]] == [3, 2]

            # Marking a playlist played updates last_played_at and orders recently played first
            assert (await c.get("/api/playlists")).json()[0]["id"] == dup["id"]
            played_orig = await c.post(f"/api/playlists/{pid}/played")
            assert played_orig.status_code == 200
            assert played_orig.json()["last_played_at"] is not None
            relisted = (await c.get("/api/playlists")).json()
            assert relisted[0]["id"] == pid

            # Favorites
            await c.post("/api/favorites/3")
            favs = (await c.get("/api/favorites")).json()
            assert len(favs) == 1 and favs[0]["id"] == 3

            # History
            await c.post("/api/history", json={"song_id": 3, "completed": True})
            await c.post("/api/history", json={"song_id": 2, "completed": False})
            hist = (await c.get("/api/history")).json()
            assert len(hist) == 2
            assert hist[0]["song"]["id"] == 2

    # Simulate application restart with a fresh FastAPI instance pointing at same SQLite file
    app2 = create_app(settings=test_settings, telegram_provider=tg)
    async with app2.router.lifespan_context(app2):
        async with AsyncClient(transport=ASGITransport(app=app2), base_url="http://test") as c2:
            await c2.post("/api/auth/login", json={"username": "testuser", "password": "secret123"})

            playlists_after = (await c2.get("/api/playlists")).json()
            assert len(playlists_after) == 2

            pl_detail = (await c2.get(f"/api/playlists/{pid}")).json()
            assert pl_detail["name"] == "Late Night Drive"
            assert [s["id"] for s in pl_detail["songs"]] == [3, 2]

            favs_after = (await c2.get("/api/favorites")).json()
            assert len(favs_after) == 1 and favs_after[0]["id"] == 3

            hist_after = (await c2.get("/api/history")).json()
            assert len(hist_after) == 2

            # Delete duplicate playlist
            del_res = await c2.delete(f"/api/playlists/{dup['id']}")
            assert del_res.status_code == 204
