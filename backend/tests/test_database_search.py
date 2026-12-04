"""Unit tests for SQLite database schema, FTS5 search, and triggers."""

from pathlib import Path
from sqlalchemy import text

from app.database import build_fts5_match_query, create_engine_and_sessionmaker, init_db
from app.models import Song


async def test_fts5_search_and_triggers(tmp_path: Path):
    db_file = tmp_path / "test_music.db"
    engine, session_factory = create_engine_and_sessionmaker(f"sqlite+aiosqlite:///{db_file}")
    await init_db(engine)

    async with session_factory() as session:
        songs = [
            Song(
                telegram_chat_id=-100111,
                telegram_message_id=1,
                telegram_file_id="fid_1",
                telegram_file_unique_id="uid_1",
                filename="01 - Daft Punk - Instant Crush.mp3",
                title="Instant Crush",
                artist="Daft Punk",
                album="Random Access Memories",
                duration=337,
                file_size=8_000_000,
                mime_type="audio/mpeg",
                is_available=True,
            ),
            Song(
                telegram_chat_id=-100111,
                telegram_message_id=2,
                telegram_file_id="fid_2",
                telegram_file_unique_id="uid_2",
                filename="midnight_city.flac",
                title="Midnight City",
                artist="M83",
                album="Hurry Up, We're Dreaming",
                duration=243,
                file_size=25_000_000,
                mime_type="audio/flac",
                is_available=True,
            ),
            Song(
                telegram_chat_id=-100111,
                telegram_message_id=3,
                telegram_file_id="fid_3",
                telegram_file_unique_id="uid_3",
                filename="deleted_song.mp3",
                title="Deleted Track",
                artist="Ghost",
                album="Void",
                duration=120,
                file_size=1_000_000,
                mime_type="audio/mpeg",
                is_available=False,
            ),
        ]
        session.add_all(songs)
        await session.commit()

        # Multi-word prefix search via FTS5
        fts_query = build_fts5_match_query("daft inst")
        res = await session.execute(
            text(
                "SELECT s.id, s.title FROM songs s "
                "JOIN songs_fts f ON s.id = f.rowid "
                "WHERE songs_fts MATCH :q AND s.is_available = 1"
            ),
            {"q": fts_query},
        )
        rows = res.fetchall()
        assert len(rows) == 1
        assert rows[0][1] == "Instant Crush"

        # Update title and verify trigger keeps FTS5 synchronized
        songs[1].title = "Wait (Remix)"
        await session.commit()

        res2 = await session.execute(
            text(
                "SELECT s.title FROM songs s "
                "JOIN songs_fts f ON s.id = f.rowid "
                "WHERE songs_fts MATCH :q"
            ),
            {"q": build_fts5_match_query("wait rem")},
        )
        assert res2.scalar_one() == "Wait (Remix)"

    await engine.dispose()
