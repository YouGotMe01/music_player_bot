"""Async scraper and downloader for Masstamilan.dev albums, tracks, and ZIP archives."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from pathlib import Path
import re
from typing import Callable, List, Optional
from urllib.parse import quote_plus, unquote, urljoin, urlparse
import zipfile

from bs4 import BeautifulSoup
import httpx

from app.services.metadata import SUPPORTED_AUDIO_EXTENSIONS

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

_CF_CHALLENGE_MARKERS = (
    "cf-browser-verification",
    "attention required! | cloudflare",
    "just a moment...",
    "checking if the site connection is secure",
)

_IGNORED_PATH_PREFIXES = (
    "/search",
    "/tamil-songs",
    "/music-directors",
    "/singers",
    "/lyricists",
    "/year",
    "/terms",
    "/privacy",
    "/contact",
    "/about",
    "/dmca",
)


class MasstamilanError(RuntimeError):
    """Base error for Masstamilan scraping/downloading failures."""


class MasstamilanBlockedError(MasstamilanError):
    """Raised when Masstamilan returns an anti-bot challenge or HTTP 403/429."""


@dataclass
class MassSearchResult:
    """Single album or track match returned from Masstamilan search."""

    title: str
    url: str
    subtitle: str = ""
    year: Optional[str] = None
    music_director: Optional[str] = None
    result_type: str = "album"


@dataclass
class MassTrack:
    """Individual song entry parsed from a Masstamilan album page."""

    title: str
    singers: str = ""
    duration_text: str = ""
    url_320: Optional[str] = None
    url_128: Optional[str] = None

    def pick_url(self, quality: str = "320") -> Optional[str]:
        if quality == "128":
            return self.url_128 or self.url_320
        return self.url_320 or self.url_128


@dataclass
class MassAlbum:
    """Parsed Masstamilan album/movie page."""

    title: str
    url: str
    year: Optional[str] = None
    music_director: Optional[str] = None
    starring: Optional[str] = None
    cover_url: Optional[str] = None
    tracks: List[MassTrack] = field(default_factory=list)
    zip_320_url: Optional[str] = None
    zip_128_url: Optional[str] = None

    def pick_zip_url(self, quality: str = "320") -> Optional[str]:
        if quality == "128":
            return self.zip_128_url or self.zip_320_url
        return self.zip_320_url or self.zip_128_url


def is_masstamilan_url(text: str) -> bool:
    """Return True if text looks like a Masstamilan URL."""
    stripped = text.strip()
    if not stripped.startswith(("http://", "https://")):
        return False
    host = urlparse(stripped).netloc.lower()
    return "masstamilan." in host


def _check_not_blocked(resp: httpx.Response) -> None:
    if resp.status_code in (403, 429, 503):
        body_lower = resp.text[:4000].lower()
        if any(m in body_lower for m in _CF_CHALLENGE_MARKERS) or resp.status_code == 403:
            raise MasstamilanBlockedError(
                f"Masstamilan returned HTTP {resp.status_code} (anti-bot/rate-limit protection). "
                "Please try again later or use a Spotify link."
            )
    resp.raise_for_status()
    body_lower = resp.text[:4000].lower()
    if any(m in body_lower for m in _CF_CHALLENGE_MARKERS):
        raise MasstamilanBlockedError(
            "Masstamilan returned a Cloudflare challenge page that cannot be bypassed automatically."
        )


def _sanitize_filename(name: str, fallback: str = "track.mp3") -> str:
    cleaned = Path(unquote(name)).name.strip()
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", cleaned).strip(" .")
    return cleaned or fallback


def _filename_from_response(resp: httpx.Response, fallback_url: str) -> str:
    cd = resp.headers.get("content-disposition", "")
    if cd:
        match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', cd, re.IGNORECASE)
        if match:
            return _sanitize_filename(match.group(1))
    final_path = urlparse(str(resp.url)).path or urlparse(fallback_url).path
    candidate = Path(unquote(final_path)).name
    if candidate and "." in candidate:
        return _sanitize_filename(candidate)
    content_type = resp.headers.get("content-type", "").lower()
    ext = ".zip" if "zip" in content_type else ".mp3"
    return _sanitize_filename(f"{candidate or 'download'}{ext}")


class MasstamilanScraper:
    """Scraper and downloader for Masstamilan.dev."""

    def __init__(
        self,
        base_url: str = "https://www.masstamilan.dev",
        transport: Optional[httpx.AsyncBaseTransport] = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._timeout = timeout_seconds

    def _make_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers=DEFAULT_HEADERS,
            follow_redirects=True,
            timeout=httpx.Timeout(self._timeout, read=120.0),
            transport=self._transport,
        )

    async def search(self, query: str, limit: int = 10) -> List[MassSearchResult]:
        """Search Masstamilan for matching albums/movies."""
        q = query.strip()
        if not q:
            return []

        search_url = f"{self.base_url}/search?keyword={quote_plus(q)}"
        async with self._make_client() as client:
            resp = await client.get(search_url)
            _check_not_blocked(resp)
            return self.parse_search_html(resp.text, limit=limit)

    def parse_search_html(self, html: str, limit: int = 10) -> List[MassSearchResult]:
        """Parse search results HTML into MassSearchResult items."""
        soup = BeautifulSoup(html, "html.parser")
        results: List[MassSearchResult] = []
        seen_urls: set[str] = set()

        # Primary Masstamilan album cards (div.a-i or div.gw / article / list items)
        cards = soup.select("div.a-i, div.gw, article.album, div.search-result, ul.list li")
        candidates = cards if cards else soup.select("a[href]")

        for node in candidates:
            link = node if node.name == "a" else node.find("a", href=True)
            if link is None or not link.get("href"):
                continue

            abs_url = urljoin(f"{self.base_url}/", link["href"].strip())
            parsed = urlparse(abs_url)
            if not parsed.path or parsed.path == "/":
                continue
            if any(parsed.path.lower().startswith(p) for p in _IGNORED_PATH_PREFIXES):
                continue
            if "masstamilan" not in parsed.netloc.lower() and not link["href"].startswith("/"):
                continue
            if abs_url in seen_urls:
                continue

            title_el = (
                node.select_one("h2, h3, .title, b, strong")
                if node.name != "a"
                else None
            )
            raw_title = (title_el.get_text(" ", strip=True) if title_el else link.get_text(" ", strip=True))
            title = re.sub(r"\s+", " ", raw_title).strip()
            if not title or len(title) < 2:
                continue

            full_text = re.sub(r"\s+", " ", node.get_text(" ", strip=True)) if node.name != "a" else ""
            year_match = re.search(r"\b(19\d{2}|20\d{2})\b", full_text or title)
            year = year_match.group(1) if year_match else None

            md_match = re.search(r"Music(?:\s*Director)?\s*:\s*([^|\n]+)", full_text, re.IGNORECASE)
            music_director = md_match.group(1).strip() if md_match else None

            subtitle_parts = []
            if year and year not in title:
                subtitle_parts.append(year)
            if music_director:
                subtitle_parts.append(music_director)

            seen_urls.add(abs_url)
            results.append(
                MassSearchResult(
                    title=title,
                    url=abs_url,
                    subtitle=" • ".join(subtitle_parts),
                    year=year,
                    music_director=music_director,
                )
            )
            if len(results) >= limit:
                break

        return results

    async def fetch_album(self, url: str) -> MassAlbum:
        """Fetch and parse a Masstamilan album/movie page."""
        abs_url = urljoin(f"{self.base_url}/", url.strip())
        async with self._make_client() as client:
            resp = await client.get(abs_url)
            _check_not_blocked(resp)
            return self.parse_album_html(resp.text, str(resp.url))

    def parse_album_html(self, html: str, page_url: str) -> MassAlbum:
        """Parse a Masstamilan album page HTML into structured tracks and ZIP links."""
        soup = BeautifulSoup(html, "html.parser")

        h1 = soup.find("h1")
        og_title = soup.find("meta", property="og:title")
        raw_title = (
            h1.get_text(" ", strip=True)
            if h1
            else (og_title.get("content", "") if og_title else "Masstamilan Album")
        )
        title = re.sub(r"\s*(?:Songs|MP3\s*Songs|Download).*$", "", raw_title, flags=re.IGNORECASE).strip() or raw_title

        cover_el = soup.select_one("figure img, div.poster img, img.cover, img[itemprop='image']")
        og_img = soup.find("meta", property="og:image")
        cover_src = (
            cover_el.get("src")
            if cover_el and cover_el.get("src")
            else (og_img.get("content") if og_img else None)
        )
        cover_url = urljoin(page_url, cover_src) if cover_src else None

        meta_text = soup.get_text("\n", strip=True)
        year_m = re.search(r"Year\s*:\s*(19\d{2}|20\d{2})", meta_text, re.IGNORECASE)
        md_m = re.search(r"Music(?:\s*Director)?\s*:\s*([^\n]+)", meta_text, re.IGNORECASE)
        cast_m = re.search(r"Starring\s*:\s*([^\n]+)", meta_text, re.IGNORECASE)

        tracks: List[MassTrack] = []
        zip_320_url: Optional[str] = None
        zip_128_url: Optional[str] = None

        # Parse track table rows
        for row in soup.select("table tr, tr[itemprop='track'], div.track-row"):
            anchors = row.find_all("a", href=True)
            if not anchors:
                continue

            url_320: Optional[str] = None
            url_128: Optional[str] = None
            fallback_url: Optional[str] = None

            for a in anchors:
                href = a["href"].strip()
                if not href or href.startswith("#"):
                    continue
                abs_href = urljoin(page_url, href)
                label = (a.get_text(" ", strip=True) + " " + href).lower()

                if "zip" in label:
                    if "320" in label and not zip_320_url:
                        zip_320_url = abs_href
                    elif "128" in label and not zip_128_url:
                        zip_128_url = abs_href
                    continue

                if any(k in label for k in ("320", "hq", "high")):
                    url_320 = abs_href
                elif any(k in label for k in ("128", "normal", "low")):
                    url_128 = abs_href
                elif any(k in label for k in ("download", "downloader", ".mp3", "/dl/")):
                    fallback_url = fallback_url or abs_href

            if not (url_320 or url_128 or fallback_url):
                continue

            if not url_320 and not url_128:
                url_320 = fallback_url

            name_el = row.select_one("[itemprop='name'], .track-name, td:first-child a, td:first-child, b, strong")
            track_title = name_el.get_text(" ", strip=True) if name_el else f"Track {len(tracks) + 1}"
            track_title = re.sub(r"^\d+[\.\)\-\s]+", "", track_title).strip() or f"Track {len(tracks) + 1}"

            singers_el = row.select_one("[itemprop='byArtist'], .singers")
            singers = singers_el.get_text(" ", strip=True) if singers_el else ""

            dur_match = re.search(r"\b(\d{1,2}:\d{2})\b", row.get_text(" ", strip=True))
            duration_text = dur_match.group(1) if dur_match else ""

            tracks.append(
                MassTrack(
                    title=track_title,
                    singers=singers,
                    duration_text=duration_text,
                    url_320=url_320,
                    url_128=url_128,
                )
            )

        # Scan standalone ZIP links outside track tables
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            label = (a.get_text(" ", strip=True) + " " + href).lower()
            if "zip" in label and not href.startswith("#"):
                abs_href = urljoin(page_url, href)
                if "128" in label:
                    zip_128_url = zip_128_url or abs_href
                else:
                    zip_320_url = zip_320_url or abs_href

        return MassAlbum(
            title=title,
            url=page_url,
            year=year_m.group(1) if year_m else None,
            music_director=md_m.group(1).strip() if md_m else None,
            starring=cast_m.group(1).strip() if cast_m else None,
            cover_url=cover_url,
            tracks=tracks,
            zip_320_url=zip_320_url,
            zip_128_url=zip_128_url,
        )

    async def download_file(
        self,
        url: str,
        dest_dir: Path,
        *,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        cancel_event: Optional[asyncio.Event] = None,
    ) -> Path:
        """Stream a file (MP3 or ZIP) into dest_dir while preserving original filename."""
        dest_dir.mkdir(parents=True, exist_ok=True)
        abs_url = urljoin(f"{self.base_url}/", url)

        async with self._make_client() as client:
            async with client.stream("GET", abs_url) as resp:
                if resp.status_code in (403, 429, 503):
                    raise MasstamilanBlockedError(
                        f"Masstamilan blocked download with HTTP {resp.status_code}."
                    )
                resp.raise_for_status()
                content_type = resp.headers.get("content-type", "").lower()
                if "text/html" in content_type:
                    raise MasstamilanBlockedError(
                        "Masstamilan returned an HTML challenge page instead of the audio file."
                    )

                filename = _filename_from_response(resp, abs_url)
                final_path = dest_dir / filename
                part_path = dest_dir / f".{filename}.part"
                total = int(resp.headers.get("content-length") or 0)
                downloaded = 0

                try:
                    with part_path.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=65536):
                            if cancel_event is not None and cancel_event.is_set():
                                raise asyncio.CancelledError("Download cancelled by user")
                            if not chunk:
                                continue
                            fh.write(chunk)
                            downloaded += len(chunk)
                            if progress_cb:
                                progress_cb(downloaded, total)
                    part_path.replace(final_path)
                    return final_path
                except BaseException:
                    part_path.unlink(missing_ok=True)
                    raise


def safe_extract_zip(zip_path: Path, extract_dir: Path) -> List[Path]:
    """Safely extract supported audio files from a ZIP archive without altering file contents."""
    extract_dir = extract_dir.resolve()
    extract_dir.mkdir(parents=True, exist_ok=True)
    extracted_files: List[Path] = []

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            member_name = Path(member.filename).name
            if not member_name or member_name.startswith("."):
                continue
            if Path(member_name).suffix.lower() not in SUPPORTED_AUDIO_EXTENSIONS:
                continue

            # Guard against Zip Slip while flattening/preserving filename cleanly
            candidate_rel = Path(member.filename)
            if candidate_rel.is_absolute() or ".." in candidate_rel.parts:
                raise MasstamilanError(f"Unsafe path in ZIP archive: {member.filename}")

            target_path = (extract_dir / member_name).resolve()
            if not str(target_path).startswith(str(extract_dir)):
                raise MasstamilanError(f"Unsafe target path in ZIP archive: {member.filename}")

            # Handle rare duplicate filenames inside nested archive folders
            if target_path.exists():
                stem = target_path.stem
                suffix = target_path.suffix
                idx = 1
                while (extract_dir / f"{stem}_{idx}{suffix}").exists():
                    idx += 1
                target_path = extract_dir / f"{stem}_{idx}{suffix}"

            with zf.open(member, "r") as src, target_path.open("wb") as dst:
                while True:
                    buf = src.read(65536)
                    if not buf:
                        break
                    dst.write(buf)

            extracted_files.append(target_path)

    return sorted(extracted_files, key=lambda p: p.name.lower())
