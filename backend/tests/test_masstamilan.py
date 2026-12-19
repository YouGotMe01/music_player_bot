"""Unit tests for Masstamilan.dev HTML parsing, safe ZIP extraction, and metadata preservation."""

from __future__ import annotations

import asyncio
from pathlib import Path
import zipfile

import httpx
import pytest

from app.services.downloader.masstamilan import (
    MasstamilanBlockedError,
    MasstamilanError,
    MasstamilanScraper,
    is_masstamilan_url,
    safe_extract_zip,
)
from tests.conftest import make_mp3_bytes


def test_is_masstamilan_url():
    assert is_masstamilan_url("https://www.masstamilan.dev/leo-songs")
    assert is_masstamilan_url("https://masstamilan.dev/jailer-2023")
    assert not is_masstamilan_url("https://open.spotify.com/track/123")
    assert not is_masstamilan_url("naa ready leo")


async def test_masstamilan_search_and_album_parsing(tmp_path: Path):
    search_html = """
    <html><body>
      <div class="a-i">
        <a href="/leo-2023-songs"><h2>Leo</h2></a>
        <div>Year: 2023 | Music Director: Anirudh Ravichander</div>
      </div>
      <div class="a-i">
        <a href="/jailer-songs"><h2>Jailer (2023)</h2></a>
        <div>Music: Anirudh Ravichander</div>
      </div>
    </body></html>
    """
    album_html = """
    <html>
      <head><meta property="og:image" content="/covers/leo.jpg" /></head>
      <body>
        <h1>Leo Songs Download</h1>
        <div>Year: 2023</div>
        <div>Music Director: Anirudh Ravichander</div>
        <div>Starring: Vijay, Trisha</div>
        <table>
          <tr itemprop="track">
            <td><span itemprop="name">1. Naa Ready</span></td>
            <td><span itemprop="byArtist">Vijay, Anirudh</span></td>
            <td>04:08</td>
            <td>
              <a href="/downloader/d/naa-ready-128.mp3">128kbps</a>
              <a href="/downloader/d/naa-ready-320.mp3">320kbps</a>
            </td>
          </tr>
          <tr itemprop="track">
            <td><span itemprop="name">2. Badass</span></td>
            <td><span itemprop="byArtist">Anirudh Ravichander</span></td>
            <td>03:49</td>
            <td>
              <a href="/downloader/d/badass-320.mp3">320kbps</a>
            </td>
          </tr>
        </table>
        <a href="/downloader/z/leo-320-zip">Download 320kbps Zip</a>
        <a href="/downloader/z/leo-128-zip">Download 128kbps Zip</a>
      </body>
    </html>
    """

    mp3_bytes = make_mp3_bytes(
        title="Naa Ready",
        artist="Vijay, Anirudh",
        album="Leo (2023)",
        tmp_dir=tmp_path,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/search" in url:
            return httpx.Response(200, text=search_html)
        if url.endswith("/leo-2023-songs"):
            return httpx.Response(200, text=album_html)
        if url.endswith("/naa-ready-320.mp3"):
            return httpx.Response(
                200,
                content=mp3_bytes,
                headers={
                    "content-disposition": 'attachment; filename="Naa Ready-320kbps.mp3"',
                    "content-length": str(len(mp3_bytes)),
                },
            )
        return httpx.Response(404)

    scraper = MasstamilanScraper(
        base_url="https://www.masstamilan.dev",
        transport=httpx.MockTransport(handler),
    )

    results = await scraper.search("Leo")
    assert len(results) == 2
    assert results[0].title == "Leo"
    assert results[0].year == "2023"
    assert results[0].music_director == "Anirudh Ravichander"

    album = await scraper.fetch_album(results[0].url)
    assert album.title == "Leo"
    assert album.year == "2023"
    assert album.music_director == "Anirudh Ravichander"
    assert album.starring == "Vijay, Trisha"
    assert album.cover_url == "https://www.masstamilan.dev/covers/leo.jpg"
    assert album.zip_320_url == "https://www.masstamilan.dev/downloader/z/leo-320-zip"
    assert album.zip_128_url == "https://www.masstamilan.dev/downloader/z/leo-128-zip"
    assert len(album.tracks) == 2
    assert album.tracks[0].title == "Naa Ready"
    assert album.tracks[0].pick_url("320").endswith("/naa-ready-320.mp3")
    assert album.tracks[0].pick_url("128").endswith("/naa-ready-128.mp3")

    dl_path = await scraper.download_file(album.tracks[0].pick_url("320"), tmp_path / "dl")
    assert dl_path.name == "Naa Ready-320kbps.mp3"
    # Verify exact bit-for-bit preservation of audio & ID3 tags
    assert dl_path.read_bytes() == mp3_bytes


async def test_masstamilan_cloudflare_block_detection():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="<html><title>Just a moment...</title></html>")

    scraper = MasstamilanScraper(
        base_url="https://www.masstamilan.dev",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(MasstamilanBlockedError):
        await scraper.search("Leo")


def test_safe_extract_zip_preserves_bytes_and_blocks_zip_slip(tmp_path: Path):
    mp3_bytes = make_mp3_bytes(title="Badass", artist="Anirudh", album="Leo", tmp_dir=tmp_path)
    zip_path = tmp_path / "album.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("Leo/Badass.mp3", mp3_bytes)
        zf.writestr("Leo/readme.txt", "promo")

    extracted = safe_extract_zip(zip_path, tmp_path / "out")
    assert len(extracted) == 1
    assert extracted[0].name == "Badass.mp3"
    assert extracted[0].read_bytes() == mp3_bytes

    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.mp3", mp3_bytes)
    with pytest.raises(MasstamilanError, match="Unsafe path"):
        safe_extract_zip(bad_zip, tmp_path / "out2")


async def test_masstamilan_download_cancellation(tmp_path: Path):
    mp3_bytes = b"0" * 1024 * 64

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=mp3_bytes)

    scraper = MasstamilanScraper(transport=httpx.MockTransport(handler))
    cancel_ev = asyncio.Event()
    cancel_ev.set()

    with pytest.raises(asyncio.CancelledError):
        await scraper.download_file(
            "https://www.masstamilan.dev/downloader/d/song.mp3",
            tmp_path / "cancel_dl",
            cancel_event=cancel_ev,
        )
