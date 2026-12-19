"""Integration tests for Telegram channel indexing, incremental sync, duplicates, and deletions."""

from sqlalchemy import select

from app.config import Settings
from app.models import Song
from app.services.indexer import ChannelIndexer
from app.services.telegram_client import TelegramMediaInfo
from tests.conftest import MockChannel, MockTelegramProvider


async def test_index_empty_channel(test_settings: Settings, db_session_factory):
    tg = MockTelegramProvider()
    tg.add_channel(MockChannel(chat_id=-1001001, title="Empty Music"))
    indexer = ChannelIndexer(test_settings, db_session_factory, tg)

    progress = await indexer.sync_all()
    assert progress.errors == 0
    assert progress.added == 0

    async with db_session_factory() as session:
        songs = (await session.execute(select(Song))).scalars().all()
        assert songs == []


async def test_index_filters_non_audio_detects_duplicates_and_incremental_sync(
    test_settings: Settings, db_session_factory
):
    tg = MockTelegramProvider()
    ch = MockChannel(
        chat_id=-1001001,
        title="My Music",
        messages={
            1: TelegramMediaInfo(
                message_id=1,
                chat_id=-1001001,
                is_audio=True,
                file_id="fid1",
                file_unique_id="uid_a",
                file_name="01 - Artist One - First Song.mp3",
                title="First Song",
                performer="Artist One",
                duration=200,
                file_size=5000,
                mime_type="audio/mpeg",
            ),
            2: TelegramMediaInfo(
                message_id=2,
                chat_id=-1001001,
                is_audio=False,
                file_id="fid2",
                file_unique_id="uid_vid",
                file_name="movie.mkv",
                mime_type="video/x-matroska",
            ),
            3: TelegramMediaInfo(
                message_id=3,
                chat_id=-1001001,
                is_audio=True,
                file_id="fid3_dup",
                file_unique_id="uid_a",  # Duplicate of msg 1
                file_name="duplicate.mp3",
                mime_type="audio/mpeg",
            ),
            4: TelegramMediaInfo(
                message_id=4,
                chat_id=-1001001,
                is_audio=False,
                file_id="fid4_flac",
                file_unique_id="uid_b",
                file_name="Artist Two - Lossless Track.flac",
                mime_type="application/octet-stream",
            ),
        },
    )
    tg.add_channel(ch)

    indexer = ChannelIndexer(test_settings, db_session_factory, tg)
    p1 = await indexer.sync_all()
    assert p1.added == 2
    assert p1.non_audio_skipped == 1
    assert p1.duplicates_skipped == 1

    # Add new message 5 (unknown) and 6 (Tamil Music Director in artist) -> incremental sync updates composer playlists
    ch.messages[5] = TelegramMediaInfo(
        message_id=5,
        chat_id=-1001001,
        is_audio=True,
        file_id="fid5",
        file_unique_id="uid_c",
        file_name="New Arrival.mp3",
        mime_type="audio/mpeg",
    )
    ch.messages[6] = TelegramMediaInfo(
        message_id=6,
        chat_id=-1001001,
        is_audio=True,
        file_id="fid6",
        file_unique_id="uid_d",
        file_name="Jailer_Track.mp3",
        title="Ala Bolelo",
        performer="Anirudh Ravichander, Arunraja Kamaraj",
        mime_type="audio/mpeg",
    )
    p2 = await indexer.sync_all(full_rescan=False)
    assert p2.processed_messages == 2
    assert p2.added == 2

    # Delete message 1 on Telegram and run full_rescan -> marked unavailable
    del ch.messages[1]
    p3 = await indexer.sync_all(full_rescan=True)
    assert p3.deleted_marked == 1

    async with db_session_factory() as session:
        song1 = await session.scalar(
            select(Song).where(Song.telegram_chat_id == -1001001, Song.telegram_message_id == 1)
        )
        assert song1 is not None
        assert song1.is_available is False

        from app.models import Playlist

        auto_pls = (
            await session.execute(select(Playlist).where(Playlist.auto_key.like("composer:%")))
        ).scalars().all()
        names = {pl.name for pl in auto_pls}
        assert "Anirudh Ravichander" in names
        assert "Unknown Composer" in names
        # Directors with zero songs in Telegram must not get empty playlists created
        assert "Harris Jayaraj" not in names


async def test_index_handles_telegram_disconnection_without_crashing(
    test_settings: Settings, db_session_factory
):
    tg = MockTelegramProvider()
    tg.connected = False
    indexer = ChannelIndexer(test_settings, db_session_factory, tg)

    progress = await indexer.sync_all()
    assert progress.errors >= 1
    assert progress.is_running is False
    assert progress.last_error is not None


async def test_pyrofork_bot_session_storage_directory(tmp_path):
    from pyrogram import Client
    from app.services.telegram_client import PyroforkTelegramClient

    settings = Settings(
        api_id=12345,
        api_hash="testhash",
        bot_token="12345:testtoken",
        cache_directory=str(tmp_path / "cache"),
    )
    tg = PyroforkTelegramClient(settings)
    assert tg.is_configured is True

    session_dir = settings.cache_dir_path.resolve() / "session"
    session_dir.mkdir(parents=True, exist_ok=True)
    client = Client(
        name="music_bot_session",
        api_id=settings.api_id,
        api_hash=settings.api_hash,
        bot_token=settings.bot_token,
        workdir=str(session_dir),
        no_updates=True,
    )
    await client.storage.open()
    try:
        assert client.storage.database.parent == session_dir
        assert client.storage.database.exists()
    finally:
        await client.storage.close()


def test_build_open_reply_variants():
    from app.services.telegram_client import PyroforkTelegramClient

    tg_empty = PyroforkTelegramClient(Settings(web_app_url=""))
    text_empty, markup_empty = tg_empty.build_open_reply()
    assert "WEB_APP_URL" in text_empty
    assert markup_empty is None

    tg_https = PyroforkTelegramClient(Settings(web_app_url="https://music.example.com"))
    text_https, markup_https = tg_https.build_open_reply()
    assert "Isaimini" in text_https
    assert markup_https is not None
    assert markup_https.inline_keyboard[0][0].web_app.url == "https://music.example.com"
    assert markup_https.inline_keyboard[1][0].url == "https://music.example.com"

    tg_local = PyroforkTelegramClient(Settings(web_app_url="http://127.0.0.1:8000"))
    text_local, markup_local = tg_local.build_open_reply()
    assert "https://" in text_local
    assert markup_local is None


def test_parsed_proxy_config():
    s_none = Settings(telegram_proxy="")
    assert s_none.parsed_proxy is None

    s_socks = Settings(telegram_proxy="socks5://alice:secret@127.0.0.1:1080")
    assert s_socks.parsed_proxy == {
        "scheme": "socks5",
        "hostname": "127.0.0.1",
        "port": 1080,
        "username": "alice",
        "password": "secret",
    }


def test_resolved_keepalive_url():
    assert Settings(web_app_url="", keepalive_url="").resolved_keepalive_url == ""
    assert (
        Settings(web_app_url="https://music.example.com/", keepalive_url="").resolved_keepalive_url
        == "https://music.example.com/api/health"
    )
    assert (
        Settings(
            web_app_url="https://music.example.com",
            keepalive_url="https://custom.example.com/ping",
        ).resolved_keepalive_url
        == "https://custom.example.com/ping"
    )


async def test_full_rescan_repairs_composer_name_titles(
    test_settings: Settings, db_session_factory
):
    tg = MockTelegramProvider()
    ch = MockChannel(
        chat_id=-1001001,
        title="My Music",
        messages={
            1: TelegramMediaInfo(
                message_id=1,
                chat_id=-1001001,
                is_audio=True,
                file_id="fid1",
                file_unique_id="uid1",
                file_name="Coolie - Powerhouse - Anirudh Ravichander.mp3",
                title="Powerhouse",
                performer="Anirudh Ravichander",
                caption="Title: Powerhouse\nArtist: Anirudh Ravichander\nAlbum: Coolie\nComposer: Anirudh Ravichander",
                mime_type="audio/mpeg",
            )
        },
    )
    tg.add_channel(ch)

    # Seed previously mis-indexed row where title was stored as composer name
    async with db_session_factory() as session:
        session.add(
            Song(
                telegram_chat_id=-1001001,
                telegram_message_id=1,
                telegram_file_id="fid1",
                telegram_file_unique_id="uid1",
                filename="Coolie - Powerhouse - Anirudh Ravichander.mp3",
                title="Anirudh Ravichander",
                artist="Coolie",
                album="Unknown Album",
                composer="Anirudh Ravichander",
                is_available=True,
            )
        )
        await session.commit()

    indexer = ChannelIndexer(test_settings, db_session_factory, tg)
    await indexer.sync_all(full_rescan=True)

    async with db_session_factory() as session:
        song = await session.scalar(
            select(Song).where(Song.telegram_chat_id == -1001001, Song.telegram_message_id == 1)
        )
        assert song is not None
        assert song.title == "Powerhouse"
        assert song.artist == "Anirudh Ravichander"
        assert song.album == "Coolie"
