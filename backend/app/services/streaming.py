"""HTTP Range parsing and chunked async audio streaming (cached & progressive)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import AsyncIterator, Optional

import aiofiles
from fastapi.responses import StreamingResponse

from app.services.cache import AudioCacheManager, InFlightDownload

_RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
STREAM_CHUNK_SIZE = 64 * 1024  # 64 KB chunks keep RAM usage minimal


class RangeNotSatisfiableError(Exception):
    """Raised when an HTTP Range header cannot be satisfied for the file size."""

    def __init__(self, file_size: int) -> None:
        super().__init__(f"Requested range not satisfiable for size {file_size}")
        self.file_size = file_size


@dataclass
class ByteRange:
    start: int
    end: int
    total: int
    is_partial: bool

    @property
    def content_length(self) -> int:
        return self.end - self.start + 1


def parse_range_header(range_header: Optional[str], file_size: int) -> ByteRange:
    """Parse an HTTP Range header against a known file size."""
    if file_size <= 0:
        raise RangeNotSatisfiableError(file_size)

    if not range_header:
        return ByteRange(start=0, end=file_size - 1, total=file_size, is_partial=False)

    header = range_header.strip()
    match = _RANGE_RE.match(header)
    if not match:
        raise RangeNotSatisfiableError(file_size)

    raw_start, raw_end = match.group(1), match.group(2)
    if not raw_start and not raw_end:
        raise RangeNotSatisfiableError(file_size)

    if not raw_start:
        suffix_len = int(raw_end)
        if suffix_len <= 0:
            raise RangeNotSatisfiableError(file_size)
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(raw_start)
        end = int(raw_end) if raw_end else file_size - 1

    if start >= file_size or start < 0 or end < start:
        raise RangeNotSatisfiableError(file_size)

    end = min(end, file_size - 1)
    return ByteRange(start=start, end=end, total=file_size, is_partial=True)


def _stream_headers(
    byte_range: ByteRange, filename: Optional[str] = None
) -> tuple[int, dict[str, str]]:
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(byte_range.content_length),
        "Cache-Control": "private, max-age=3600",
    }
    if filename:
        safe_name = filename.replace('"', "")
        headers["Content-Disposition"] = f'inline; filename="{safe_name}"'

    status_code = 206 if byte_range.is_partial else 200
    if byte_range.is_partial:
        headers["Content-Range"] = (
            f"bytes {byte_range.start}-{byte_range.end}/{byte_range.total}"
        )
    return status_code, headers


async def _iter_file_range(
    cache_mgr: AudioCacheManager,
    file_path: Path,
    byte_range: ByteRange,
    chunk_size: int = STREAM_CHUNK_SIZE,
) -> AsyncIterator[bytes]:
    remaining = byte_range.content_length
    async with cache_mgr.pin_reader(file_path):
        async with aiofiles.open(file_path, "rb") as fp:
            await fp.seek(byte_range.start)
            while remaining > 0:
                to_read = min(chunk_size, remaining)
                data = await fp.read(to_read)
                if not data:
                    break
                remaining -= len(data)
                yield data


async def _iter_progressive_range(
    cache_mgr: AudioCacheManager,
    state: InFlightDownload,
    byte_range: ByteRange,
    chunk_size: int = STREAM_CHUNK_SIZE,
) -> AsyncIterator[bytes]:
    """Stream bytes while Telegram download appends to `state.part_path`."""
    cursor = byte_range.start
    end = byte_range.end

    while cursor <= end:
        async with state.cond:
            while (
                not state.done
                and not state.ready_to_finalize
                and state.bytes_written <= cursor
            ):
                await state.cond.wait()

            if state.error is not None:
                break

            # Once finalized, stream directly from final_path
            if state.done or state.ready_to_finalize:
                if state.final_path.exists():
                    rem_range = ByteRange(
                        start=cursor,
                        end=end,
                        total=byte_range.total,
                        is_partial=byte_range.is_partial,
                    )
                    break
                if state.ready_to_finalize and not state.done:
                    # Finalization is waiting for part_readers == 0; wait for state.done
                    await state.cond.wait()
                    continue

            available = state.bytes_written - cursor
            if available <= 0:
                break
            to_read = min(chunk_size, available, end - cursor + 1)
            state.part_readers += 1

        try:
            async with aiofiles.open(state.part_path, "rb") as fp:
                await fp.seek(cursor)
                data = await fp.read(to_read)
        finally:
            async with state.cond:
                state.part_readers -= 1
                state.cond.notify_all()

        if not data:
            break
        cursor += len(data)
        yield data

    # Hand off any remaining tail bytes once final_path exists on disk
    if cursor <= end and state.error is None and state.final_path.exists():
        tail_range = ByteRange(
            start=cursor,
            end=end,
            total=byte_range.total,
            is_partial=byte_range.is_partial,
        )
        async for data in _iter_file_range(cache_mgr, state.final_path, tail_range, chunk_size):
            yield data


def build_audio_stream_response(
    cache_mgr: AudioCacheManager,
    file_path: Path,
    mime_type: str,
    range_header: Optional[str],
    filename: Optional[str] = None,
) -> StreamingResponse:
    """Create a FastAPI StreamingResponse supporting 200 OK and 206 Partial Content."""
    file_size = file_path.stat().st_size
    byte_range = parse_range_header(range_header, file_size)
    status_code, headers = _stream_headers(byte_range, filename)

    return StreamingResponse(
        _iter_file_range(cache_mgr, file_path, byte_range),
        status_code=status_code,
        media_type=mime_type or "audio/mpeg",
        headers=headers,
    )


def build_progressive_stream_response(
    cache_mgr: AudioCacheManager,
    state: InFlightDownload,
    byte_range: ByteRange,
    mime_type: str,
    filename: Optional[str] = None,
) -> StreamingResponse:
    """Create a progressive StreamingResponse backed by an active InFlightDownload."""
    status_code, headers = _stream_headers(byte_range, filename)
    return StreamingResponse(
        _iter_progressive_range(cache_mgr, state, byte_range),
        status_code=status_code,
        media_type=mime_type or "audio/mpeg",
        headers=headers,
    )
