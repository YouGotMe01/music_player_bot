"""Unit tests for DownloadManager, duplicate detection, metadata preservation, and status formatting."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import List, Optional

from sqlalchemy import select

from app.config import Settings
from app.models import DownloadJob, Song
from app.services.downloader.bot_handlers import (
    _build_album_quality_reply,
    _build_web_quality_reply,
    parse_command_args,
)
from app.services.downloader.download_manager import DownloadManager
from app.services.downloader.masstamilan import MassAlbum, MassTrack
from app.services.downloader.spotify_downloader import (
    SpotDLError,
    SpotDLRunner,
    _extract_failed_spotify_urls,
    _extract_first_error_url,
    _read_saved_errors,
    build_subprocess_env,
    canonicalize_spotify_url,
)
from app.services.downloader.web_downloader import (
    WebMusicDownloader,
    extract_masstamilan_query,
    is_youtube_url,
)
from app.services.indexer import ChannelIndexer
from tests.conftest import MockChannel, MockTelegramProvider, make_mp3_bytes


class _FakeMassScraper:
    def __init__(self, album: MassAlbum, track_payloads: dict[str, bytes]) -> None:
        self._album = album
        self._payloads = track_payloads

    async def fetch_album(self, url: str) -> MassAlbum:
        return self._album

    async def download_file(
        self,
        url: str,
        dest_dir: Path,
        *,
        progress_cb=None,
        cancel_event=None,
    ) -> Path:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError()
        dest_dir.mkdir(parents=True, exist_ok=True)
        fname = url.rsplit("/", 1)[-1]
        out = dest_dir / fname
        data = self._payloads[fname]
        out.write_bytes(data)
        if progress_cb:
            progress_cb(len(data), len(data))
        return out


class _FakeSpotDLRunner:
    def __init__(self, files_to_create: dict[str, bytes], delay: float = 0.0) -> None:
        self._files = files_to_create
        self._delay = delay

    async def download(
        self,
        query_or_url: str,
        staging_dir: Path,
        *,
        quality: str = "auto",
        on_line=None,
        on_process=None,
        on_errors=None,
        cancel_event=None,
    ) -> List[Path]:
        staging_dir.mkdir(parents=True, exist_ok=True)
        if self._delay > 0:
            await asyncio.sleep(self._delay)
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError()
        created: List[Path] = []
        for name, data in self._files.items():
            p = staging_dir / name
            p.write_bytes(data)
            created.append(p)
        return created


def test_parse_command_args():
    assert parse_command_args("/dl https://open.spotify.com/track/123 -q 320 -f") == (
        "https://open.spotify.com/track/123",
        "320",
        True,
    )
    assert parse_command_args("/mass@mybot Leo 2023 --zip") == ("Leo 2023", "zip", False)
    assert parse_command_args("/spotify -q=flac Ilaiyaraaja") == ("Ilaiyaraaja", "flac", False)


def test_spotdl_command_and_callback_data_limits(test_settings: Settings):
    runner = SpotDLRunner(test_settings)
    cmd_flac = runner.build_command("https://open.spotify.com/track/abc", "flac")
    assert "--format" in cmd_flac
    assert "flac" in cmd_flac

    cmd_mp3 = runner.build_command("https://open.spotify.com/track/abc", "320")
    assert "mp3" in cmd_mp3
    assert "320k" in cmd_mp3

    album = MassAlbum(
        title="Leo",
        url="https://www.masstamilan.dev/leo",
        tracks=[MassTrack(title="Naa Ready", url_320="https://example.com/1.mp3")],
        zip_320_url="https://example.com/320.zip",
        zip_128_url="https://example.com/128.zip",
    )
    _text, markup = _build_album_quality_reply(album, "deadbeef")
    for row in markup.inline_keyboard:
        for btn in row:
            assert len(btn.callback_data.encode("utf-8")) <= 64

    _wtext, wmarkup = _build_web_quality_reply("Leo", "Anirudh", "2023", 8, "deadbeef")
    for row in wmarkup.inline_keyboard:
        for btn in row:
            assert len(btn.callback_data.encode("utf-8")) <= 64

    assert is_youtube_url("https://music.youtube.com/watch?v=abc")
    assert is_youtube_url("https://youtu.be/abc")
    assert not is_youtube_url("https://open.spotify.com/track/abc")
    assert extract_masstamilan_query("https://www.masstamilan.dev/leo-2023-songs") == "leo 2023"

    auth_settings = Settings(
        spotify_client_id="cid",
        spotify_client_secret="csec",
    )
    auth_cmd = SpotDLRunner(auth_settings).build_command("https://open.spotify.com/track/abc", "320")
    assert "--use-official-api" in auth_cmd
    assert "--print-errors" in auth_cmd

    web_dl = WebMusicDownloader(test_settings)
    yt_cmd = web_dl.build_command("https://music.youtube.com/watch?v=123", Path("."), "flac")
    assert "--audio-format" in yt_cmd
    assert "flac" in yt_cmd


async def test_web_pipeline_uploads_to_channel(
    test_settings: Settings, db_session_factory, tmp_path: Path
):
    tg = MockTelegramProvider()
    ch = MockChannel(chat_id=-1001001, title="Music Dump")
    tg.add_channel(ch)

    song_bytes = make_mp3_bytes(
        title="Naa Ready",
        artist="Anirudh Ravichander",
        album="Leo",
        tmp_dir=tmp_path,
    )
    fake_web = _FakeSpotDLRunner({"Anirudh - Naa Ready.mp3": song_bytes})
    indexer = ChannelIndexer(test_settings, db_session_factory, tg)
    mgr = DownloadManager(
        test_settings,
        db_session_factory,
        tg,
        indexer,
        web_downloader=fake_web,  # type: ignore[arg-type]
    )
    task = await mgr.enqueue(
        user_id=101,
        chat_id=101,
        source="web",
        query_or_url="https://music.youtube.com/watch?v=123",
        title="Naa Ready",
    )
    assert task.async_task is not None
    await task.async_task
    assert task.status == "completed"
    assert task.uploaded_tracks == 1
    assert ch.payloads[1] == song_bytes


async def test_masstamilan_pipeline_uploads_preserves_bytes_and_skips_duplicates(
    test_settings: Settings, db_session_factory, tmp_path: Path
):
    tg = MockTelegramProvider()
    ch = MockChannel(chat_id=-1001001, title="Music Dump")
    tg.add_channel(ch)

    # Tiny valid 1x1 JPEG bytes for cover test
    cover = (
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
    track1_bytes = make_mp3_bytes(
        title="Naa Ready",
        artist="Vijay",
        album="Leo",
        cover_bytes=cover,
        tmp_dir=tmp_path,
    )
    track2_bytes = make_mp3_bytes(
        title="Badass",
        artist="Anirudh",
        album="Leo",
        tmp_dir=tmp_path,
    )

    album = MassAlbum(
        title="Leo",
        url="https://www.masstamilan.dev/leo-songs",
        year="2023",
        music_director="Anirudh",
        tracks=[
            MassTrack(
                title="Naa Ready",
                singers="Vijay",
                url_320="https://www.masstamilan.dev/d/Naa_Ready.mp3",
            ),
            MassTrack(
                title="Badass",
                singers="Anirudh",
                url_320="https://www.masstamilan.dev/d/Badass.mp3",
            ),
        ],
    )
    fake_mass = _FakeMassScraper(
        album,
        {"Naa_Ready.mp3": track1_bytes, "Badass.mp3": track2_bytes},
    )
    indexer = ChannelIndexer(test_settings, db_session_factory, tg)
    mgr = DownloadManager(
        test_settings,
        db_session_factory,
        tg,
        indexer,
        masstamilan=fake_mass,  # type: ignore[arg-type]
    )

    task1 = await mgr.enqueue(
        user_id=101,
        chat_id=101,
        source="masstamilan",
        query_or_url=album.url,
        quality="320",
    )
    assert task1.async_task is not None
    await task1.async_task

    assert task1.status == "completed"
    assert task1.uploaded_tracks == 2
    assert task1.skipped_duplicates == 0
    assert len(ch.messages) == 2
    # Exact untouched file bytes uploaded to channel
    assert ch.payloads[1] == track1_bytes
    assert ch.payloads[2] == track2_bytes
    assert ch.messages[1].title == "Naa Ready"
    assert ch.messages[1].performer == "Vijay"
    assert ch.messages[1].has_thumb is True

    # Verify ChannelIndexer indexed both uploaded tracks into SQLite
    async with db_session_factory() as session:
        songs = (await session.execute(select(Song))).scalars().all()
        assert len(songs) == 2

    # Second run without --force should skip both as duplicates
    task2 = await mgr.enqueue(
        user_id=101,
        chat_id=101,
        source="masstamilan",
        query_or_url=album.url,
        quality="320",
    )
    assert task2.async_task is not None
    await task2.async_task

    assert task2.status == "completed"
    assert task2.uploaded_tracks == 0
    assert task2.skipped_duplicates == 2
    assert len(ch.messages) == 2

    # Third run with force=True re-uploads
    task3 = await mgr.enqueue(
        user_id=101,
        chat_id=101,
        source="masstamilan",
        query_or_url=album.url,
        quality="320",
        force=True,
    )
    assert task3.async_task is not None
    await task3.async_task
    assert task3.uploaded_tracks == 2


async def test_spotify_pipeline_and_cancellation(
    test_settings: Settings, db_session_factory, tmp_path: Path
):
    tg = MockTelegramProvider()
    ch = MockChannel(chat_id=-1001001, title="Music Dump")
    tg.add_channel(ch)

    song_bytes = make_mp3_bytes(
        title="Kanmani Anbodu",
        artist="Kamal Haasan, S. Janaki",
        album="Guna",
        tmp_dir=tmp_path,
    )
    fake_spot = _FakeSpotDLRunner({"Kamal Haasan - Kanmani Anbodu.mp3": song_bytes})
    indexer = ChannelIndexer(test_settings, db_session_factory, tg)
    mgr = DownloadManager(
        test_settings,
        db_session_factory,
        tg,
        indexer,
        spotdl=fake_spot,  # type: ignore[arg-type]
    )

    task = await mgr.enqueue(
        user_id=101,
        chat_id=101,
        source="spotify",
        query_or_url="https://open.spotify.com/track/abc123",
    )
    assert task.async_task is not None
    await task.async_task

    assert task.status == "completed"
    assert task.uploaded_tracks == 1
    assert ch.payloads[1] == song_bytes

    # Test cancellation on slow spotdl task & status board formatting
    slow_spot = _FakeSpotDLRunner({"Slow.mp3": song_bytes}, delay=2.0)
    mgr_slow = DownloadManager(
        test_settings,
        db_session_factory,
        tg,
        indexer,
        spotdl=slow_spot,  # type: ignore[arg-type]
    )
    t_cancel = await mgr_slow.enqueue(
        user_id=101,
        chat_id=101,
        source="spotify",
        query_or_url="https://open.spotify.com/track/slow999",
        title="Slow Track",
    )
    await asyncio.sleep(0.05)
    board = mgr_slow.format_status_board()
    assert "Slow Track" in board
    assert t_cancel.gid in board
    assert await mgr_slow.cancel_task(t_cancel.gid) is True
    assert t_cancel.async_task is not None
    try:
        await t_cancel.async_task
    except asyncio.CancelledError:
        pass
    assert t_cancel.status == "cancelled"

    async with db_session_factory() as session:
        job = await session.scalar(select(DownloadJob).where(DownloadJob.gid == t_cancel.gid))
        assert job is not None
        assert job.status == "cancelled"


async def test_spotdl_audio_provider_error_fallback_and_unwrapped_errors(
    test_settings: Settings, tmp_path: Path, monkeypatch
):
    env = build_subprocess_env()
    assert env["COLUMNS"] == "500"
    assert env["NO_COLOR"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8"
    assert env["PYTHONUNBUFFERED"] == "1"

    err_file = tmp_path / ".spotdl-errors.txt"
    err_file.write_text(
        "2026-12-19-15-41-12\n"
        "https://open.spotify.com/track/6Ac6qpgKmphjNHog5pMhgd - AudioProviderError: "
        "YT-DLP download error - https://music.youtube.com/watch?v=X1qWgqdgSoI\n",
        encoding="utf-8",
    )
    saved = _read_saved_errors(err_file)
    assert len(saved) == 1
    assert "YT-DLP download error" in saved[0]
    assert _extract_first_error_url(saved) == "https://music.youtube.com/watch?v=X1qWgqdgSoI"

    runner = SpotDLRunner(test_settings)
    cmd = runner.build_command(
        "https://open.spotify.com/track/6Ac6qpgKmphjNHog5pMhgd",
        "320",
        audio_providers=["soundcloud", "youtube"],
        save_errors_path=err_file,
    )
    audio_idx = cmd.index("--audio")
    assert cmd[audio_idx + 1 : audio_idx + 3] == ["soundcloud", "youtube"]
    assert cmd[cmd.index("--threads") + 1] == "1"
    assert any(arg.startswith("--yt-dlp-args=--sleep-requests 1") for arg in cmd)
    assert "--save-errors" in cmd and str(err_file) in cmd

    # Primary provider throws AudioProviderError -> retries with SoundCloud/YouTube fallback and succeeds
    calls: list[tuple[str, Optional[list[str]]]] = []
    out_file = tmp_path / "fallback.mp3"

    async def fake_run_once(
        _q,
        _dir,
        audio_format,
        *,
        audio_providers=None,
        on_line=None,
        on_process=None,
        on_errors=None,
        cancel_event=None,
    ):
        calls.append((audio_format, list(audio_providers) if audio_providers else None))
        if len(calls) == 1:
            raise SpotDLError(
                "spotDL completed without producing any audio files. Details: "
                "https://open.spotify.com/track/6Ac6qpgKmphjNHog5pMhgd - AudioProviderError: "
                "YT-DLP download error - https://music.youtube.com/watch?v=X1qWgqdgSoI\n"
                "Underlying yt-dlp error: ERROR: [youtube] X1qWgqdgSoI: Sign in to confirm you're not a bot."
            )
        out_file.write_bytes(b"mp3")
        return [out_file]

    monkeypatch.setattr(runner, "_run_once", fake_run_once)
    files = await runner.download(
        "https://open.spotify.com/track/6Ac6qpgKmphjNHog5pMhgd",
        tmp_path,
        quality="auto",
    )
    assert files == [out_file]
    assert calls == [
        ("flac", ["youtube-music", "youtube", "soundcloud"]),
        ("320", ["soundcloud", "youtube"]),
    ]

    # When both primary and fallback fail, keep the informative error containing Underlying yt-dlp error
    out_file.unlink()
    calls.clear()

    async def fake_both_fail(
        _q,
        _dir,
        audio_format,
        *,
        audio_providers=None,
        on_line=None,
        on_process=None,
        on_errors=None,
        cancel_event=None,
    ):
        calls.append((audio_format, list(audio_providers) if audio_providers else None))
        if len(calls) == 1:
            raise SpotDLError(
                "AudioProviderError: YT-DLP download error - https://music.youtube.com/watch?v=X1qWgqdgSoI\n"
                "Underlying yt-dlp error: ERROR: [youtube] X1qWgqdgSoI: Sign in to confirm you're not a bot."
            )
        raise SpotDLError("AudioProviderError: LookupError")

    monkeypatch.setattr(runner, "_run_once", fake_both_fail)
    try:
        await runner.download(
            "https://open.spotify.com/track/6Ac6qpgKmphjNHog5pMhgd",
            tmp_path,
            quality="auto",
        )
        raise AssertionError("Expected SpotDLError")
    except SpotDLError as exc:
        assert "Underlying yt-dlp error:" in str(exc)


async def test_spotdl_partial_playlist_retries_failed_tracks_and_reports_errors(
    test_settings: Settings, tmp_path: Path, monkeypatch
):
    dirty_url = (
        "https://open.spotify.com/playlist/6U6ik3Y2TxjWZmJLaemzSY"
        "?si=gGb80nXjQDy_kCEC0w7Yng&utm_source=copy-link&sci=spotify%3Acard-config%3A6ZEY65BtIwYsHIajHq0Yrk"
    )
    assert (
        canonicalize_spotify_url(dirty_url)
        == "https://open.spotify.com/playlist/6U6ik3Y2TxjWZmJLaemzSY"
    )

    err_file = tmp_path / ".spotdl-errors.txt"
    failed_lines = [
        f"https://open.spotify.com/track/track{i:02d} - AudioProviderError: YT-DLP download error"
        for i in range(25)
    ]
    err_file.write_text("2026-12-19-23-00-00\n" + "\n".join(failed_lines) + "\n", encoding="utf-8")
    all_errs = _read_saved_errors(err_file)
    assert len(all_errs) == 25
    assert len(_extract_failed_spotify_urls(all_errs)) == 25

    runner = SpotDLRunner(test_settings)
    calls: list[tuple[object, str, list[str]]] = []
    f_primary = tmp_path / "p1.mp3"
    f_retry = tmp_path / "r1.mp3"

    async def fake_partial(
        target,
        _dir,
        audio_format,
        *,
        audio_providers=None,
        on_line=None,
        on_process=None,
        on_errors=None,
        cancel_event=None,
    ):
        calls.append((target, audio_format, list(audio_providers or [])))
        if len(calls) == 1:
            assert target == "https://open.spotify.com/playlist/6U6ik3Y2TxjWZmJLaemzSY"
            f_primary.write_bytes(b"ok")
            if on_errors:
                on_errors(all_errs)
            return [f_primary]
        if len(calls) == 2:
            assert isinstance(target, list) and len(target) == 20
            f_retry.write_bytes(b"recovered")
            if on_errors:
                on_errors([f"{target[0]} - LookupError: No results"])
            return [f_retry]
        assert isinstance(target, list) and len(target) == 5
        if on_errors:
            on_errors([f"{u} - LookupError: No results" for u in target[:2]])
        return []

    monkeypatch.setattr(runner, "_run_once", fake_partial)
    reported: list[str] = []
    files = await runner.download(dirty_url, tmp_path, quality="auto", on_errors=reported.extend)

    assert len(files) == 2
    assert len(calls) == 3
    assert calls[1][1:] == ("320", ["soundcloud", "youtube"])
    assert calls[2][1:] == ("320", ["soundcloud", "youtube"])
    assert len(reported) == 3
