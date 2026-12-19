"""Fetch and crop composer/music director portraits for auto-generated composer playlists.

Primary source: Wikipedia `pageimages` API (free, no API key).
Fallback source: YouTube Music artist search via `ytmusicapi` inside the isolated venv.
"""

from __future__ import annotations

import asyncio
from io import BytesIO
import logging
from pathlib import Path
import re
import sys
from typing import Dict, List, Optional, Sequence

import httpx
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import Playlist
from app.services.downloader.spotify_downloader import (
    build_subprocess_env,
    download_cover_image,
    resolve_isolated_python,
)

logger = logging.getLogger(__name__)

COMPOSER_PREFIX = "composer:"
UNKNOWN_COMPOSER_KEY = f"{COMPOSER_PREFIX}__unknown__"

WIKIPEDIA_API_URL = "https://en.wikipedia.org/w/api.php"
WIKIPEDIA_USER_AGENT = (
    "IsaiminiMusicPlayer/1.0 (https://github.com/isaimini; personal music library)"
)
COMPOSER_COVER_SIZE = 512
_WIKI_BATCH_SIZE = 25
_MIN_IMAGE_DIM = 64

# Ambiguous single-token or shortened Wikipedia titles
_WIKI_TITLE_OVERRIDES: Dict[str, str] = {
    "k": "K (composer)",
    "thaman": "S. Thaman",
    "sam cs": "Sam C. S.",
    "ofro": "ofRo",
}

_NON_PHOTO_EXTS = (".svg", ".gif")
_GOOGLE_THUMB_SIZE_RE = re.compile(r"=w\d+-h\d+(?=-|$)")


def _wiki_headers() -> Dict[str, str]:
    return {"User-Agent": WIKIPEDIA_USER_AGENT}


def crop_portrait_to_square_jpeg(
    image_bytes: bytes,
    size: int = COMPOSER_COVER_SIZE,
    *,
    vertical_bias: float = 0.18,
) -> Optional[bytes]:
    """Decode an image, apply an upward-biased square crop, and encode as RGB JPEG."""
    if not image_bytes:
        return None
    try:
        with Image.open(BytesIO(image_bytes)) as raw:
            img = ImageOps.exif_transpose(raw)
            width, height = img.size
            if width < _MIN_IMAGE_DIM or height < _MIN_IMAGE_DIM:
                return None

            if img.mode in ("RGBA", "LA", "P"):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (24, 24, 24))
                bg.paste(rgba, mask=rgba.split()[-1])
                img = bg
            elif img.mode != "RGB":
                img = img.convert("RGB")

            side = min(width, height)
            left = (width - side) // 2
            if height > width:
                # Bias vertical crop slightly upward so heads/faces aren't clipped
                top = int((height - side) * max(0.0, min(1.0, vertical_bias)))
            else:
                top = (height - side) // 2
            cropped = img.crop((left, top, left + side, top + side))
            resized = cropped.resize((size, size), Image.Resampling.LANCZOS)

            buf = BytesIO()
            resized.save(buf, format="JPEG", quality=88, optimize=True)
            return buf.getvalue()
    except Exception as exc:
        logger.debug("Failed to crop composer image: %s", exc)
        return None


def _is_usable_photo_url(url: str) -> bool:
    clean = (url or "").split("?", 1)[0].strip().lower()
    if not clean.startswith(("http://", "https://")):
        return False
    return not clean.endswith(_NON_PHOTO_EXTS)


async def fetch_wikipedia_composer_thumbnails(
    names: Sequence[str],
    *,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    timeout: float = 10.0,
) -> Dict[str, str]:
    """Resolve Wikipedia `pageimages` thumbnail URLs for composer names in batches."""
    cleaned_names: List[str] = []
    seen: set[str] = set()
    for raw in names:
        name = (raw or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        cleaned_names.append(name)

    if not cleaned_names:
        return {}

    results: Dict[str, str] = {}
    async with httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=True,
        headers=_wiki_headers(),
        transport=transport,
    ) as client:
        for start in range(0, len(cleaned_names), _WIKI_BATCH_SIZE):
            batch = cleaned_names[start : start + _WIKI_BATCH_SIZE]
            query_to_names: Dict[str, List[str]] = {}
            for orig in batch:
                title = _WIKI_TITLE_OVERRIDES.get(orig.casefold(), orig)
                query_to_names.setdefault(title, []).append(orig)

            try:
                resp = await client.get(
                    WIKIPEDIA_API_URL,
                    params={
                        "action": "query",
                        "titles": "|".join(query_to_names.keys()),
                        "prop": "pageimages",
                        "piprop": "thumbnail",
                        "pithumbsize": "600",
                        "pilimit": "max",
                        "redirects": "1",
                        "format": "json",
                    },
                )
                if resp.status_code != 200:
                    logger.debug("Wikipedia pageimages returned HTTP %s", resp.status_code)
                    continue
                payload = resp.json()
            except Exception as exc:
                logger.debug("Wikipedia pageimages lookup failed: %s", exc)
                continue

            query_obj = payload.get("query") or {}
            normalized_map = {
                item["from"]: item["to"]
                for item in (query_obj.get("normalized") or [])
                if isinstance(item, dict) and "from" in item and "to" in item
            }
            redirect_map = {
                item["from"]: item["to"]
                for item in (query_obj.get("redirects") or [])
                if isinstance(item, dict) and "from" in item and "to" in item
            }
            thumbs_by_title: Dict[str, str] = {}
            for page in (query_obj.get("pages") or {}).values():
                if not isinstance(page, dict) or "missing" in page:
                    continue
                title = str(page.get("title") or "").strip()
                thumb_url = str((page.get("thumbnail") or {}).get("source") or "").strip()
                if title and _is_usable_photo_url(thumb_url):
                    thumbs_by_title[title] = thumb_url

            for req_title, orig_names in query_to_names.items():
                resolved = normalized_map.get(req_title, req_title)
                for _ in range(5):
                    nxt = redirect_map.get(resolved)
                    if not nxt or nxt == resolved:
                        break
                    resolved = nxt
                thumb_url = thumbs_by_title.get(resolved)
                if thumb_url:
                    for orig in orig_names:
                        results[orig] = thumb_url

    return results


async def fetch_ytmusic_artist_thumbnail(
    name: str,
    *,
    timeout: float = 20.0,
) -> Optional[str]:
    """Search YouTube Music for an artist portrait URL via ytmusicapi in the isolated venv."""
    cleaned = (name or "").strip()
    if not cleaned:
        return None

    py_bin = resolve_isolated_python()
    python_exe = str(py_bin) if py_bin is not None else sys.executable

    script = """
import json, re, sys
from ytmusicapi import YTMusic

def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").casefold()).strip()

target = sys.argv[1]
target_norm = norm(target)
yt = YTMusic()
artists = yt.search(target, filter="artists", limit=5) or []

chosen = None
for item in artists:
    aname = norm(item.get("artist") or item.get("name") or "")
    if not aname:
        continue
    if aname == target_norm:
        chosen = item
        break
    if chosen is None and (target_norm in aname or aname in target_norm):
        chosen = item

if chosen is None:
    print("")
    raise SystemExit(0)

thumbs = chosen.get("thumbnails") or []
thumbs = [t for t in thumbs if isinstance(t, dict) and t.get("url")]
if not thumbs:
    print("")
    raise SystemExit(0)

best = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
print(best["url"])
""".strip()

    try:
        proc = await asyncio.create_subprocess_exec(
            python_exe,
            "-c",
            script,
            cleaned,
            env=build_subprocess_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        if proc.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            logger.debug("ytmusicapi artist lookup failed for %r: %s", cleaned, err)
            return None
        url = stdout.decode("utf-8", errors="replace").strip()
        if not _is_usable_photo_url(url):
            return None
        return url
    except Exception as exc:
        logger.debug("ytmusicapi artist lookup error for %r: %s", cleaned, exc)
        return None


async def fetch_composer_image_bytes(
    name: str,
    *,
    wiki_urls: Optional[Dict[str, str]] = None,
    transport: Optional[httpx.AsyncBaseTransport] = None,
    allow_ytmusic_fallback: bool = True,
) -> Optional[bytes]:
    """Fetch a composer portrait (Wikipedia first, YouTube Music fallback) as 512x512 JPEG."""
    candidates: List[str] = []

    if wiki_urls is not None:
        wiki_url = wiki_urls.get(name)
    else:
        wiki_map = await fetch_wikipedia_composer_thumbnails([name], transport=transport)
        wiki_url = wiki_map.get(name)
    if wiki_url:
        candidates.append(wiki_url)

    for url in candidates:
        downloaded = await download_cover_image(
            url,
            headers=_wiki_headers(),
            transport=transport,
        )
        if downloaded is not None:
            raw_bytes, _ext = downloaded
            cropped = await asyncio.to_thread(crop_portrait_to_square_jpeg, raw_bytes)
            if cropped is not None:
                return cropped

    if allow_ytmusic_fallback:
        yt_url = await fetch_ytmusic_artist_thumbnail(name)
        if yt_url:
            yt_candidates: List[str] = []
            upsized = _GOOGLE_THUMB_SIZE_RE.sub("=w544-h544", yt_url)
            if upsized != yt_url:
                yt_candidates.append(upsized)
            yt_candidates.append(yt_url)
            for candidate_url in yt_candidates:
                downloaded = await download_cover_image(
                    candidate_url,
                    transport=transport,
                )
                if downloaded is not None:
                    raw_bytes, _ext = downloaded
                    cropped = await asyncio.to_thread(crop_portrait_to_square_jpeg, raw_bytes)
                    if cropped is not None:
                        return cropped

    return None


async def backfill_composer_covers(
    session_factory: async_sessionmaker[AsyncSession],
    artwork_dir: Path,
    *,
    wiki_transport: Optional[httpx.AsyncBaseTransport] = None,
    allow_ytmusic_fallback: bool = True,
) -> int:
    """Populate missing cover images for `composer:*` playlists and return count saved."""
    covers_dir = artwork_dir / "playlists"
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(Playlist.id, Playlist.name, Playlist.cover_image_filename).where(
                    Playlist.auto_key.like(f"{COMPOSER_PREFIX}%"),
                    Playlist.auto_key != UNKNOWN_COMPOSER_KEY,
                )
            )
        ).all()

    missing: List[tuple[int, str]] = []
    for pid, name, cover_filename in rows:
        if cover_filename:
            cover_path = covers_dir / Path(cover_filename).name
            if cover_path.is_file() and cover_path.stat().st_size > 0:
                continue
        missing.append((pid, name))

    if not missing:
        return 0

    wiki_urls = await fetch_wikipedia_composer_thumbnails(
        [name for _pid, name in missing],
        transport=wiki_transport,
    )

    saved_count = 0
    covers_dir.mkdir(parents=True, exist_ok=True)
    for pid, name in missing:
        jpeg_bytes = await fetch_composer_image_bytes(
            name,
            wiki_urls=wiki_urls,
            transport=wiki_transport,
            allow_ytmusic_fallback=allow_ytmusic_fallback,
        )
        if not jpeg_bytes:
            continue

        filename = f"composer_{pid}.jpg"
        final_path = covers_dir / filename
        tmp_path = covers_dir / f".{filename}.tmp"
        await asyncio.to_thread(tmp_path.write_bytes, jpeg_bytes)
        await asyncio.to_thread(tmp_path.replace, final_path)

        async with session_factory() as session:
            pl = await session.get(Playlist, pid)
            if pl is None:
                final_path.unlink(missing_ok=True)
                continue
            pl.cover_image_filename = filename
            await session.commit()
        saved_count += 1
        logger.info("Saved composer cover for %r (%s)", name, filename)

    return saved_count
