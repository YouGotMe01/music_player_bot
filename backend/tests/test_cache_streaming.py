"""Tests for bounded LRU cache, single-flight download locking, and HTTP Range streaming."""

import asyncio
from pathlib import Path
import time
import os

from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import Song
from app.services.cache import AudioCacheManager
from app.services.streaming import RangeNotSatisfiableError, parse_range_header
from app.services.telegram_client import TelegramMediaInfo, TelegramUnavailableError
from tests.conftest import MockChannel, MockTelegramProvider, make_mp3_bytes


def test_parse_range_header_cases():
    r_full = parse_range_header(None, 1000)
    assert (r_full.start, r_full.end, r_full.is_partial) == (0, 999, False)

    r_open = parse_range_header("bytes=250-", 1000)
    assert (r_open.start, r_open.end, r_open.is_partial) == (250, 999, True)

    r_slice = parse_range_header("bytes=100-199", 1000)
    assert (r_slice.start, r_slice.end, r_slice.content_length) == (100, 199, 100)

    r_suffix = parse_range_header("bytes=-100", 1000)
    assert (r_suffix.start, r_suffix.end, r_suffix.content_length) == (900, 999, 100)

    try:
        parse_range_header("bytes=1500-2000", 1000)
        assert False, "Expected RangeNotSatisfiableError"
    except RangeNotSatisfiableError as exc:
        assert exc.file_size == 1000


async def test_lru_cache_eviction_and_clear(test_settings: Settings, db_session_factory):
    test_settings.cache_max_size_gb = 0.0002  # ~209 KB limit
    tg = MockTelegramProvider()
    cache_mgr = AudioCacheManager(test_settings, db_session_factory, tg)

    # Create 3 fake cached files of 100 KB each with distinct access times
    f1 = cache_mgr.cache_dir / "1.mp3"
    f2 = cache_mgr.cache_dir / "2.mp3"
    f3 = cache_mgr.cache_dir / "3.mp3"
    now = time.time()
    for idx, f in enumerate((f1, f2, f3)):
        f.write_bytes(b"x" * 100_000)
        os.utime(f, (now - (30 - idx * 10), now - (30 - idx * 10)))

    await cache_mgr.evict_if_needed(incoming_bytes=0)
    # Oldest (1.mp3) must be evicted so remaining <= ~209 KB
    assert not f1.exists()
    assert f2.exists()
    assert f3.exists()

    removed = await cache_mgr.clear_cache()
    assert removed == 2
    assert (await cache_mgr.get_stats()).used_bytes == 0


async def test_streaming_range_concurrent_locking_and_edge_cases(
    test_settings: Settings, tmp_path: Path
):
    payload_1 = make_mp3_bytes(
        title="Embedded Stream Title",
        artist="Embedded Stream Artist",
        album="Stream Album",
        frames=400,  # ~166 KB -> spans multiple 64KB stream chunks
        cover_bytes=b"\xff\xd8\xff\xe0COVERDATA",
        tmp_dir=tmp_path,
    )
    tg = MockTelegramProvider()
    tg.download_delay_seconds = 0.05
    tg.add_channel(
        MockChannel(
            chat_id=-1001001,
            title="Music",
            messages={
                1: TelegramMediaInfo(
                    message_id=1,
                    chat_id=-1001001,
                    is_audio=True,
                    file_id="fid_1",
                    file_unique_id="uid_1",
                    file_name="track_one.mp3",
                    file_size=len(payload_1),
                    mime_type="audio/mpeg",
                ),
                2: TelegramMediaInfo(
                    message_id=2,
                    chat_id=-1001001,
                    is_audio=True,
                    file_id="fid_2",
                    file_unique_id="uid_2",
                    file_name="deleted_later.mp3",
                    file_size=4000,
                    mime_type="audio/mpeg",
                ),
            },
            payloads={1: payload_1},  # Message 2 intentionally missing payload (deleted on TG)
        )
    )

    app = create_app(settings=test_settings, telegram_provider=tg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Login
            r_login = await client.post(
                "/api/auth/login",
                json={"username": "testuser", "password": "secret123"},
            )
            assert r_login.status_code == 200

            # Trigger sync
            r_sync = await client.post("/api/library/sync?wait=true", json={"full_rescan": False})
            assert r_sync.status_code == 200
            assert r_sync.json()["added"] == 2

            # Concurrent stream requests for song 1 must only download once from Telegram!
            responses = await asyncio.gather(
                *[
                    client.get("/api/songs/1/stream", headers={"Range": "bytes=0-1023"})
                    for _ in range(5)
                ]
            )
            for resp in responses:
                assert resp.status_code == 206
                assert resp.headers["Accept-Ranges"] == "bytes"
                assert resp.headers["Content-Range"] == f"bytes 0-1023/{len(payload_1)}"
                assert resp.content == payload_1[:1024]

            assert tg.download_calls[(-1001001, 1)] == 1

            # Full stream (200 OK)
            full_resp = await client.get("/api/songs/1/stream")
            assert full_resp.status_code == 200
            assert full_resp.content == payload_1

            # Seek near end of file
            tail_start = len(payload_1) - 500
            tail_resp = await client.get(
                "/api/songs/1/stream", headers={"Range": f"bytes={tail_start}-"}
            )
            assert tail_resp.status_code == 206
            assert tail_resp.headers["Content-Range"] == (
                f"bytes {tail_start}-{len(payload_1) - 1}/{len(payload_1)}"
            )
            assert tail_resp.content == payload_1[tail_start:]

            # Out-of-bounds Range -> 416
            bad_range = await client.get(
                "/api/songs/1/stream", headers={"Range": f"bytes={len(payload_1) + 50}-"}
            )
            assert bad_range.status_code == 416

            # Embedded artwork and ID3 metadata were enriched into SQLite!
            art_resp = await client.get("/api/songs/1/artwork")
            assert art_resp.status_code == 200
            assert art_resp.content == b"\xff\xd8\xff\xe0COVERDATA"

            song_resp = await client.get("/api/songs/1")
            assert song_resp.json()["title"] == "Embedded Stream Title"
            assert song_resp.json()["artist"] == "Embedded Stream Artist"

            # Deleted Telegram message -> 410 Gone and marked is_available=False
            del_resp = await client.get("/api/songs/2/stream")
            assert del_resp.status_code == 410

            # Prefetch endpoint returns 202 and caches track in background
            pre_cached = await client.post("/api/songs/1/prefetch")
            assert pre_cached.status_code == 202
            assert pre_cached.json()["status"] == "cached"

            async with app.state.session_factory() as session:
                s2 = await session.scalar(select(Song).where(Song.id == 2))
                assert s2 is not None and s2.is_available is False

            # Telegram connection interruption during uncached download -> 503 & no .part leftovers
            tg.add_channel(
                MockChannel(
                    chat_id=-1001001,
                    title="Music",
                    messages={
                        1: tg.channels[-1001001].messages[1],
                        3: TelegramMediaInfo(
                            message_id=3,
                            chat_id=-1001001,
                            is_audio=True,
                            file_id="fid_3",
                            file_unique_id="uid_3",
                            file_name="interrupted.mp3",
                            file_size=2048,
                            mime_type="audio/mpeg",
                        ),
                    },
                    payloads={1: payload_1, 3: b"123"},
                )
            )
            await client.post("/api/library/sync?wait=true", json={"full_rescan": False})
            tg.fail_on_download = TelegramUnavailableError("Connection reset")
            r_err = await client.get("/api/songs/3/stream")
            assert r_err.status_code == 503
            assert list(app.state.cache_manager.cache_dir.glob("*.part")) == []


async def test_compat_mp3_transcode_and_truncated_cache_guard(
    test_settings: Settings, monkeypatch, tmp_path: Path
):
    flac_bytes = b"fLaC" + b"\x00" * 4096
    compat_mp3_bytes = make_mp3_bytes(title="Compat Song", frames=6, tmp_dir=tmp_path)

    tg = MockTelegramProvider()
    tg.add_channel(
        MockChannel(
            chat_id=-1001001,
            title="Music",
            messages={
                1: TelegramMediaInfo(
                    message_id=1,
                    chat_id=-1001001,
                    is_audio=True,
                    file_id="fid_flac",
                    file_unique_id="uid_flac",
                    file_name="YouTube Track.flac",
                    file_size=len(flac_bytes),
                    mime_type="audio/mpeg",  # intentionally generic; guess_mime_type should resolve audio/flac
                ),
                2: TelegramMediaInfo(
                    message_id=2,
                    chat_id=-1001001,
                    is_audio=True,
                    file_id="fid_trunc",
                    file_unique_id="uid_trunc",
                    file_name="Truncated Track.mp3",
                    file_size=8192,
                    mime_type="audio/mpeg",
                ),
            },
            payloads={1: flac_bytes, 2: b"short-truncated-bytes"},
        )
    )

    import app.services.cache as cache_mod

    monkeypatch.setattr(cache_mod.shutil, "which", lambda name: "ffmpeg" if name == "ffmpeg" else None)

    ffmpeg_calls = 0

    class _FakeFfmpegProc:
        def __init__(self, out_path: Path) -> None:
            self.returncode = 0
            self._out = out_path

        async def communicate(self):
            self._out.write_bytes(compat_mp3_bytes)
            return b"", b""

    async def _fake_exec(*cmd, **_kwargs):
        nonlocal ffmpeg_calls
        ffmpeg_calls += 1
        return _FakeFfmpegProc(Path(cmd[-1]))

    monkeypatch.setattr(cache_mod.asyncio, "create_subprocess_exec", _fake_exec)

    app = create_app(settings=test_settings, telegram_provider=tg)
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post("/api/auth/login", json={"username": "testuser", "password": "secret123"})
            await client.post("/api/library/sync?wait=true", json={"full_rescan": False})

            # Original FLAC stream corrects generic mime_type fallback to audio/flac
            orig = await client.get("/api/songs/1/stream", headers={"Range": "bytes=0-3"})
            assert orig.status_code == 206
            assert orig.headers["content-type"].startswith("audio/flac")

            # Compat MP3 transcode endpoint serves 200 & 206 MP3 and caches across repeated hits
            compat_res = await client.get("/api/songs/1/stream?compat=mp3", headers={"Range": "bytes=0-127"})
            assert compat_res.status_code == 206
            assert compat_res.headers["content-type"].startswith("audio/mpeg")
            assert compat_res.content == compat_mp3_bytes[:128]

            compat_full = await client.get("/api/songs/1/stream?compat=mp3")
            assert compat_full.status_code == 200
            assert compat_full.content == compat_mp3_bytes
            assert ffmpeg_calls == 1

            # Truncated download (< file_size) must NOT stay cached as complete on disk
            trunc_res = await client.get("/api/songs/2/stream?compat=mp3")
            assert trunc_res.status_code == 503
            assert app.state.cache_manager.find_cached_path(2) is None
