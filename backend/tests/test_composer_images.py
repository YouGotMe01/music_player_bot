"""Unit tests for automatic composer portrait fetching, cropping, and playlist cover backfill."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image
import pytest

from app.database import create_engine_and_sessionmaker, init_db
from app.models import Playlist
from app.services import composer_images
from app.services.auto_playlists import UNKNOWN_COMPOSER_KEY, sync_composer_playlists
from app.services.composer_images import (
    COMPOSER_COVER_SIZE,
    WIKIPEDIA_USER_AGENT,
    backfill_composer_covers,
    crop_portrait_to_square_jpeg,
    fetch_wikipedia_composer_thumbnails,
)


def _make_portrait_bytes(width: int, height: int, mode: str = "RGB", fmt: str = "PNG") -> bytes:
    img = Image.new(mode, (width, height), (200, 30, 30, 255) if mode == "RGBA" else (200, 30, 30))
    # Bottom half blue so we can verify top-biased vertical cropping
    for y in range(height // 2, height):
        for x in range(width):
            img.putpixel((x, y), (30, 60, 220, 255) if mode == "RGBA" else (30, 60, 220))
    buf = BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def test_crop_portrait_to_square_jpeg_biases_top_and_handles_rgba():
    portrait = _make_portrait_bytes(400, 800, mode="RGB", fmt="PNG")
    out = crop_portrait_to_square_jpeg(portrait)
    assert out is not None
    with Image.open(BytesIO(out)) as img:
        assert img.size == (COMPOSER_COVER_SIZE, COMPOSER_COVER_SIZE)
        assert img.format == "JPEG"
        top_pixel = img.getpixel((256, 20))
        bottom_pixel = img.getpixel((256, 490))
        # Red top dominates top area; vertical crop starts at 0.18 * 400 = 72, so 400px window is y=72..472
        assert top_pixel[0] > 150 and top_pixel[2] < 80
        # Bottom of cropped window is y=472 (inside blue bottom half y=400..800)
        assert bottom_pixel[2] > 150 and bottom_pixel[0] < 80

    rgba = _make_portrait_bytes(300, 300, mode="RGBA", fmt="PNG")
    rgba_out = crop_portrait_to_square_jpeg(rgba)
    assert rgba_out is not None
    with Image.open(BytesIO(rgba_out)) as img:
        assert img.mode == "RGB"
        assert img.size == (COMPOSER_COVER_SIZE, COMPOSER_COVER_SIZE)

    tiny = _make_portrait_bytes(32, 32)
    assert crop_portrait_to_square_jpeg(tiny) is None


@pytest.mark.asyncio
async def test_fetch_wikipedia_composer_thumbnails_handles_redirects_overrides_and_svg():
    seen_ua: list[str] = []
    seen_titles: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_ua.append(request.headers.get("user-agent", ""))
        seen_titles.append(request.url.params.get("titles", ""))
        return httpx.Response(
            200,
            json={
                "query": {
                    "normalized": [{"from": "Ilayaraaja", "to": "Ilayaraaja"}],
                    "redirects": [{"from": "Ilayaraaja", "to": "Ilaiyaraaja"}],
                    "pages": {
                        "1": {
                            "title": "A. R. Rahman",
                            "thumbnail": {"source": "https://upload.wikimedia.org/rahman.jpg"},
                        },
                        "2": {
                            "title": "Ilaiyaraaja",
                            "thumbnail": {"source": "https://upload.wikimedia.org/raaja.jpg"},
                        },
                        "3": {
                            "title": "K (composer)",
                            "thumbnail": {"source": "https://upload.wikimedia.org/k.jpg"},
                        },
                        "4": {
                            "title": "SvgOnly",
                            "thumbnail": {"source": "https://upload.wikimedia.org/logo.svg"},
                        },
                        "-1": {"title": "MissingComposer", "missing": ""},
                    },
                }
            },
        )

    transport = httpx.MockTransport(handler)
    thumbs = await fetch_wikipedia_composer_thumbnails(
        ["A. R. Rahman", "Ilayaraaja", "K", "SvgOnly", "MissingComposer"],
        transport=transport,
    )

    assert seen_ua == [WIKIPEDIA_USER_AGENT]
    assert "K (composer)" in seen_titles[0]
    assert thumbs == {
        "A. R. Rahman": "https://upload.wikimedia.org/rahman.jpg",
        "Ilayaraaja": "https://upload.wikimedia.org/raaja.jpg",
        "K": "https://upload.wikimedia.org/k.jpg",
    }


@pytest.mark.asyncio
async def test_backfill_composer_covers_uses_wiki_then_ytmusic_and_skips_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_path = tmp_path / "test.db"
    artwork_dir = tmp_path / "artwork"
    covers_dir = artwork_dir / "playlists"
    covers_dir.mkdir(parents=True, exist_ok=True)
    existing_cover = covers_dir / "existing.jpg"
    existing_cover.write_bytes(_make_portrait_bytes(128, 128, fmt="JPEG"))

    engine, session_factory = create_engine_and_sessionmaker(f"sqlite+aiosqlite:///{db_path}")
    await init_db(engine)

    async with session_factory() as session:
        pl_rahman = Playlist(name="A. R. Rahman", auto_key="composer:a. r. rahman")
        pl_indie = Playlist(name="New Indie", auto_key="composer:new indie")
        pl_existing = Playlist(
            name="Harris Jayaraj",
            auto_key="composer:harris jayaraj",
            cover_image_filename="existing.jpg",
        )
        pl_unknown = Playlist(name="Unknown Composer", auto_key=UNKNOWN_COMPOSER_KEY)
        session.add_all([pl_rahman, pl_indie, pl_existing, pl_unknown])
        await session.commit()
        rahman_id, indie_id, existing_id, unknown_id = (
            pl_rahman.id,
            pl_indie.id,
            pl_existing.id,
            pl_unknown.id,
        )

    fake_jpg = _make_portrait_bytes(320, 480, fmt="JPEG")
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        if request.url.host == "en.wikipedia.org":
            titles = request.url.params.get("titles", "")
            assert "Harris Jayaraj" not in titles
            assert "Unknown Composer" not in titles
            return httpx.Response(
                200,
                json={
                    "query": {
                        "pages": {
                            "1": {
                                "title": "A. R. Rahman",
                                "thumbnail": {"source": "https://upload.wikimedia.org/rahman.jpg"},
                            },
                            "-1": {"title": "New Indie", "missing": ""},
                        }
                    }
                },
            )
        if str(request.url) in (
            "https://upload.wikimedia.org/rahman.jpg",
            "https://lh3.googleusercontent.com/indie_artist.jpg",
        ):
            return httpx.Response(200, content=fake_jpg)
        return httpx.Response(404)

    async def fake_ytmusic(name: str):
        return "https://lh3.googleusercontent.com/indie_artist.jpg" if name == "New Indie" else None

    monkeypatch.setattr(composer_images, "fetch_ytmusic_artist_thumbnail", fake_ytmusic)

    saved = await backfill_composer_covers(
        session_factory,
        artwork_dir,
        wiki_transport=httpx.MockTransport(handler),
    )
    assert saved == 2

    async with session_factory() as session:
        p1 = await session.get(Playlist, rahman_id)
        p2 = await session.get(Playlist, indie_id)
        p3 = await session.get(Playlist, existing_id)
        p4 = await session.get(Playlist, unknown_id)
        assert p1.cover_image_filename == f"composer_{rahman_id}.jpg"
        assert p2.cover_image_filename == f"composer_{indie_id}.jpg"
        assert p3.cover_image_filename == "existing.jpg"
        assert p4.cover_image_filename is None

    for fn in (f"composer_{rahman_id}.jpg", f"composer_{indie_id}.jpg"):
        path = covers_dir / fn
        assert path.is_file()
        with Image.open(path) as img:
            assert img.size == (COMPOSER_COVER_SIZE, COMPOSER_COVER_SIZE)

    # Pruning empty composer playlist cleans up orphan cover file
    async with session_factory() as session:
        await sync_composer_playlists(session, artwork_dir=artwork_dir)
    assert not (covers_dir / f"composer_{rahman_id}.jpg").exists()

    await engine.dispose()
