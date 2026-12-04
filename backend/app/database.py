"""Async SQLite database engine, session factory, pragmas, and FTS5 setup."""

from pathlib import Path
import re
from typing import AsyncGenerator

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.models import Base

FTS5_STATEMENTS = [
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS songs_fts USING fts5(
        title,
        artist,
        album,
        filename,
        content='songs',
        content_rowid='id',
        tokenize='unicode61 remove_diacritics 2'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS songs_ai AFTER INSERT ON songs BEGIN
        INSERT INTO songs_fts(rowid, title, artist, album, filename)
        VALUES (new.id, new.title, new.artist, new.album, new.filename);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS songs_ad AFTER DELETE ON songs BEGIN
        INSERT INTO songs_fts(songs_fts, rowid, title, artist, album, filename)
        VALUES ('delete', old.id, old.title, old.artist, old.album, old.filename);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS songs_au AFTER UPDATE ON songs BEGIN
        INSERT INTO songs_fts(songs_fts, rowid, title, artist, album, filename)
        VALUES ('delete', old.id, old.title, old.artist, old.album, old.filename);
        INSERT INTO songs_fts(rowid, title, artist, album, filename)
        VALUES (new.id, new.title, new.artist, new.album, new.filename);
    END
    """,
]


def _ensure_sqlite_dir(async_url: str) -> bool:
    """Create parent directory for file-backed SQLite databases; return True if file-backed."""
    if ":memory:" in async_url:
        return False
    prefix = "sqlite+aiosqlite:///"
    if async_url.startswith(prefix):
        db_path = Path(async_url[len(prefix) :])
        if db_path.parent:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        return True
    return False


def create_engine_and_sessionmaker(
    async_url: str,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Create an async SQLAlchemy engine configured for SQLite concurrency."""
    is_file = _ensure_sqlite_dir(async_url)
    engine = create_async_engine(
        async_url,
        echo=False,
        future=True,
        connect_args={"timeout": 30},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        if is_file:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA temp_store=MEMORY")
        cursor.close()

    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    return engine, session_factory


async def init_db(engine: AsyncEngine) -> None:
    """Initialize database tables, indexes, and FTS5 virtual table + triggers."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        for stmt in FTS5_STATEMENTS:
            await conn.execute(text(stmt))


def build_fts5_match_query(raw_query: str) -> str:
    """Convert user search text into a safe multi-word FTS5 prefix query."""
    tokens = re.findall(r"[\w]+", raw_query.strip(), flags=re.UNICODE)
    if not tokens:
        return ""
    return " ".join(f'"{token}"*' for token in tokens[:10])


async def get_db_session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session
