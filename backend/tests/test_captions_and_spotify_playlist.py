"""Tests for Telegram upload captions (with quality) and Spotify playlist auto-creation with cover art."""

from __future__ import annotations

from pathlib import Path
from typing import List

import httpx
from httpx import ASGITransport, AsyncClient
from mutagen.id3 import ID3, TALB, TCOM, TCON, TDRC, TIT2, TPE1, TRCK
from sqlalchemy import select

from app.config import Settings
from app.main import create_app
from app.models import Playlist, Song
import app.services.downloader.download_manager as dm_mod
from app.services.downloader.download_manager import (
    DownloadManager,
    format_audio_caption,
)
from app.services.downloader.spotify_downloader import (
    SpotifyPlaylistInfo,
    download_cover_image,
    extract_spotify_playlist_id,
    fetch_spotify_playlist_info,
    is_spotify_playlist_url,
)
from app.services.indexer import ChannelIndexer
from app.services.metadata import extract_embedded_metadata, resolve_metadata
from app.services.telegram_client import TelegramMediaInfo
from tests.conftest import MockChannel, MockTelegramProvider, make_mp3_bytes

_TINY_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00"
    b"\xff\xdb\x00C\x00\x03\x02\x02\x03\x02\x02\x03\x03\x03\x03\x04\x03\x03\x04\x05"
    b"\x08\x05\x05\x04\x04\x05\n\x07\x07\x06\x08\x0c\n\x0c\x0c\x0b\n\x0b\x0b\r"
    b"\x0e\x12\x10\r\x0e\x11\x0e\x0b\x0b\x10\x16\x10\x11\x13\x14\x15\x15\x15\x0c\x0f"
    b"\x17\x18\x16\x14\x18\x12\x14\x15\x14\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01"
    b"\x01\x11\x00\xff\xc4\x00\x14\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x08\xff\xc4\x00\x14\x10\x01\x00\x00\x00\x00\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\xff\xda\x00\x08\x01\x01\x00\x00?\x00\x7f"
    b"\xff\xd9"
)


def _make_rich_mp3(path: Path, title: str, artist: str, album: str) -> bytes:
    raw = make_mp3_bytes(title=title, artist=artist, album=album, frames=12, tmp_dir=path.parent)
    path.write_bytes(raw)
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TALB(encoding=3, text=album))
    tags.add(TCOM(encoding=3, text="A. R. Rahman"))
    tags.add(TDRC(encoding=3, text="2024"))
    tags.add(TCON(encoding=3, text="Soundtrack"))
    tags.add(TRCK(encoding=3, text="1/5"))
    tags.save(path)
    return path.read_bytes()


def test_format_audio_caption_includes_metadata_quality_and_escapes_html(tmp_path: Path):
    mp3_path = tmp_path / "song.mp3"
    _make_rich_mp3(mp3_path, "Song <One> & Two", "Artist_A", "Movie [HD]")
    embedded = extract_embedded_metadata(mp3_path)
    resolved = resolve_metadata(filename=mp3_path.name, embedded_file_path=mp3_path)

    caption = format_audio_caption(mp3_path, embedded, resolved)
    assert "<b>Title:</b> Song &lt;One&gt; &amp; Two" in caption
    assert "<b>Artist:</b> Artist_A" in caption
    assert "<b>Album:</b> Movie [HD]" in caption
    assert "<b>Composer:</b> A. R. Rahman" in caption
    assert "<b>Year:</b> 2024" in caption
    assert "<b>Genre:</b> Soundtrack" in caption
    assert "<b>Track:</b> 1/5" in caption
    assert "<b>Quality:</b> MP3" in caption
    assert "kbps" in caption
    assert "<b>Size:</b>" in caption


async def test_spotify_playlist_oembed_and_cover_download():
    assert is_spotify_playlist_url("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc")
    assert is_spotify_playlist_url("spotify:playlist:37i9dQZF1DXcBWIGoYBM5M")
    assert not is_spotify_playlist_url("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")
    assert extract_spotify_playlist_id("https://open.spotify.com/intl-en/playlist/AbC123") == "AbC123"

    def handler(request: httpx.Request) -> httpx.Response:
        if "oembed" in str(request.url):
            return httpx.Response(
                200,
                json={"title": "Tamil Chill Mix", "thumbnail_url": "https://i.scdn.co/image/cover.jpg"},
            )
        if str(request.url).endswith("cover.jpg"):
            return httpx.Response(200, content=_TINY_JPEG)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    info = await fetch_spotify_playlist_info(
        "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M",
        transport=transport,
    )
    assert info is not None
    assert info.name == "Tamil Chill Mix"
    assert info.cover_url == "https://i.scdn.co/image/cover.jpg"

    cover = await download_cover_image(info.cover_url, transport=transport)
    assert cover == (_TINY_JPEG, ".jpg")


class _FakePlaylistSpotDL:
    def __init__(self, files: dict[str, bytes]) -> None:
        self._files = files

    async def download(self, *_args, **_kwargs) -> List[Path]:
        staging_dir: Path = _args[1]
        staging_dir.mkdir(parents=True, exist_ok=True)
        out: List[Path] = []
        for name, data in self._files.items():
            p = staging_dir / name
            p.write_bytes(data)
            out.append(p)
        return out


async def test_spotify_playlist_creates_playlist_with_cover_and_existing_duplicates(
    test_settings: Settings, monkeypatch, tmp_path: Path
):
    tg = MockTelegramProvider()
    ch = MockChannel(chat_id=-1001001, title="Music Ocean")
    tg.add_channel(ch)

    existing_bytes = _make_rich_mp3(tmp_path / "existing.mp3", "Existing Song", "Anirudh", "Old Film")
    new_bytes = _make_rich_mp3(tmp_path / "new.mp3", "Fresh Song", "AR Rahman", "New Film")
    ch.messages[1] = TelegramMediaInfo(
        message_id=1,
        chat_id=-1001001,
        is_audio=True,
        file_id="fid_1",
        file_unique_id="uid_1",
        file_name="existing.mp3",
        title="Existing Song",
        performer="Anirudh",
        duration=200,
        file_size=len(existing_bytes),
        mime_type="audio/mpeg",
    )
    ch.payloads[1] = existing_bytes

    async def _fake_info(_url: str):
        return SpotifyPlaylistInfo(
            playlist_id="pl123",
            name="Weekend Vibes",
            cover_url="https://i.scdn.co/image/weekend.jpg",
            description="Imported from Spotify",
        )

    async def _fake_cover(_url: str):
        return (_TINY_JPEG, ".jpg")

    monkeypatch.setattr(dm_mod, "fetch_spotify_playlist_info", _fake_info)
    monkeypatch.setattr(dm_mod, "download_cover_image", _fake_cover)

    app = create_app(settings=test_settings, telegram_provider=tg)
    async with app.router.lifespan_context(app):
        # Seed one existing song already in the channel & DB
        async with app.state.session_factory() as session:
            existing_song = Song(
                telegram_chat_id=-1001001,
                telegram_message_id=1,
                telegram_file_id="fid_1",
                telegram_file_unique_id="uid_1",
                filename="existing.mp3",
                title="Existing Song",
                artist="Anirudh",
                album="Old Film",
                duration=200,
                file_size=len(existing_bytes),
                mime_type="audio/mpeg",
                audio_codec="MP3",
                is_available=True,
            )
            session.add(existing_song)
            await session.commit()

        app.state.download_manager.spotdl = _FakePlaylistSpotDL(
            {"01 Existing Song.mp3": existing_bytes, "02 Fresh Song.mp3": new_bytes}
        )

        task = await app.state.download_manager.enqueue(
            user_id=101,
            chat_id=101,
            source="spotify",
            query_or_url="https://open.spotify.com/playlist/pl123",
        )
        assert task.async_task is not None
        await task.async_task

        assert task.status == "completed"
        assert task.title == "Weekend Vibes"
        assert task.uploaded_tracks == 1
        assert task.skipped_duplicates == 1
        assert task.created_playlist_name == "Weekend Vibes"
        assert task.created_playlist_count == 2

        # Verify uploaded message caption includes metadata labels & quality
        uploaded_msg = ch.messages[2]
        assert uploaded_msg.caption is not None
        assert "<b>Title:</b> Fresh Song" in uploaded_msg.caption
        assert "<b>Quality:</b> MP3" in uploaded_msg.caption

        # Verify API serves playlist + custom cover + duplicate copies cover + delete cleans cover
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            await client.post(
                "/api/auth/login",
                json={"username": "testuser", "password": "secret123"},
            )
            playlists = (await client.get("/api/playlists")).json()
            pl = next(p for p in playlists if p["name"] == "Weekend Vibes")
            assert pl["auto_key"] is None
            assert pl["has_cover_image"] is True
            assert pl["song_count"] == 2

            cover_resp = await client.get(f"/api/playlists/{pl['id']}/cover")
            assert cover_resp.status_code == 200
            assert cover_resp.content == _TINY_JPEG

            dup_resp = await client.post(f"/api/playlists/{pl['id']}/duplicate")
            assert dup_resp.status_code == 201
            dup_pl = dup_resp.json()
            assert dup_pl["has_cover_image"] is True

            async with app.state.session_factory() as session:
                db_pl = await session.scalar(select(Playlist).where(Playlist.id == pl["id"]))
                cover_file = test_settings.artwork_dir_path / "playlists" / db_pl.cover_image_filename
                assert cover_file.exists()

            del_resp = await client.delete(f"/api/playlists/{pl['id']}")
            assert del_resp.status_code == 204
            assert not cover_file.exists()
