"""Unit tests for metadata extraction, filename parsing, and audio format detection."""

import struct
from pathlib import Path

from mutagen.id3 import APIC, ID3, TALB, TCOM, TIT2, TPE1

from app.services.metadata import (
    guess_mime_type,
    is_supported_audio,
    parse_filename_metadata,
    resolve_metadata,
)


def _create_minimal_mp3_with_id3(
    path: Path, title: str, artist: str, album: str, composer: str = "", cover: bytes = b""
) -> None:
    """Create a valid minimal MP3 frame with ID3v2 tags for testing."""
    # Valid MPEG1 Layer3 128kbps 44100Hz frame header (0xFF 0xFB 0x90 0x00) + 413 bytes padding = 417 bytes
    frame = b"\xff\xfb\x90\x00" + b"\x00" * 413
    path.write_bytes(frame * 3)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=title))
    tags.add(TPE1(encoding=3, text=artist))
    tags.add(TALB(encoding=3, text=album))
    if composer:
        tags.add(TCOM(encoding=3, text=composer))
    if cover:
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=cover))
    tags.save(path)


def test_is_supported_audio():
    assert is_supported_audio(filename="track.mp3", mime_type=None) is True
    assert is_supported_audio(filename="lossless.FLAC", mime_type="application/octet-stream") is True
    assert is_supported_audio(filename="voice.ogg", mime_type="audio/ogg") is True
    assert is_supported_audio(filename="unknown", mime_type=None, is_telegram_audio=True) is True
    assert is_supported_audio(filename="movie.mkv", mime_type="video/x-matroska") is False
    assert is_supported_audio(filename="poster.jpg", mime_type="image/jpeg") is False
    assert is_supported_audio(filename="notes.pdf", mime_type="application/pdf") is False


def test_parse_filename_metadata_patterns():
    assert parse_filename_metadata("01 - Daft Punk - Instant Crush [320kbps].mp3") == (
        "Instant Crush",
        "Daft Punk",
        None,
    )
    assert parse_filename_metadata("Pink_Floyd_-_Dark_Side_-_Time_(FLAC).flac") == (
        "Time",
        "Pink Floyd",
        "Dark Side",
    )
    assert parse_filename_metadata("03. Midnight City.mp3") == (
        "Midnight City",
        None,
        None,
    )
    assert parse_filename_metadata(None) == (None, None, None)


def test_metadata_priority_embedded_over_filename_over_telegram(tmp_path: Path):
    mp3_path = tmp_path / "Filename Artist - Filename Title.mp3"
    _create_minimal_mp3_with_id3(
        mp3_path,
        title="Embedded Title",
        artist="Embedded Artist",
        album="Embedded Album",
        composer="Anirudh Ravichander",
        cover=b"\xff\xd8\xff\xe0FAKEJPEG",
    )

    meta = resolve_metadata(
        filename=mp3_path.name,
        telegram_title="TG Title",
        telegram_performer="TG Performer",
        telegram_duration=240,
        telegram_mime_type="audio/mpeg",
        embedded_file_path=mp3_path,
    )

    assert meta.title == "Embedded Title"
    assert meta.artist == "Embedded Artist"
    assert meta.album == "Embedded Album"
    assert meta.composer == "Anirudh Ravichander"
    assert meta.artwork_bytes == b"\xff\xd8\xff\xe0FAKEJPEG"
    assert meta.artwork_mime == "image/jpeg"
    assert meta.mime_type == "audio/mpeg"


def test_metadata_priority_filename_over_telegram_when_no_embedded():
    meta = resolve_metadata(
        filename="02 - Radiohead - Reckoner.flac",
        telegram_title="TG Title",
        telegram_performer="TG Performer",
        telegram_duration=290,
        telegram_mime_type="audio/flac",
        embedded_file_path=None,
    )
    assert meta.title == "Reckoner"
    assert meta.artist == "Radiohead"
    assert meta.album == "Unknown Album"
    assert meta.duration == 290
    assert meta.audio_codec == "FLAC"


def test_metadata_falls_back_gracefully_on_corrupt_or_incomplete_file(tmp_path: Path):
    corrupt_file = tmp_path / "broken_track.mp3"
    corrupt_file.write_bytes(b"not-a-valid-mp3-header")

    meta = resolve_metadata(
        filename="broken_track.mp3",
        telegram_title="Fallback TG Title",
        telegram_performer="Fallback Artist",
        telegram_duration=123,
        telegram_mime_type=None,
        embedded_file_path=corrupt_file,
    )
    assert meta.title == "broken track"
    assert meta.artist == "Fallback Artist"
    assert meta.duration == 123
    assert guess_mime_type("track.opus") == "audio/opus"


def test_extract_composer_from_vorbis_does_not_raise_value_error():
    from types import SimpleNamespace
    from mutagen._vorbis import VCommentDict
    from app.services.metadata import _extract_composer_from_raw

    # VorbisComment raises ValueError on non-ASCII keys like "\xa9wrt"
    empty_vorbis = VCommentDict()
    empty_vorbis["TITLE"] = ["Never Gonna Give You Up"]
    assert _extract_composer_from_raw(SimpleNamespace(tags=empty_vorbis)) is None

    with_composer = VCommentDict()
    with_composer["COMPOSER"] = ["Stock Aitken Waterman"]
    assert _extract_composer_from_raw(SimpleNamespace(tags=with_composer)) == "Stock Aitken Waterman"


def test_resolve_metadata_caption_and_composer_swap_guards():
    # 1. Structured caption Title/Artist overrides reversed filename segments
    meta_cap = resolve_metadata(
        filename="Leo - Naa Ready - Anirudh Ravichander.flac",
        telegram_title="Naa Ready",
        telegram_performer="Anirudh Ravichander, Vijay",
        telegram_caption=(
            "Title: Naa Ready\n"
            "Artist: Anirudh Ravichander, Vijay\n"
            "Album: Leo\n"
            "Composer: Anirudh Ravichander"
        ),
        embedded_file_path=None,
    )
    assert meta_cap.title == "Naa Ready"
    assert meta_cap.artist == "Anirudh Ravichander, Vijay"
    assert meta_cap.album == "Leo"
    assert meta_cap.composer == "Anirudh Ravichander"

    # 2. Without caption, Telegram metadata catches swapped "Title - Artist" filenames
    meta_tg_swap = resolve_metadata(
        filename="Kadavule Vidai - Anirudh Ravichander.mp3",
        telegram_title="Kadavule Vidai",
        telegram_performer="Anirudh Ravichander",
        embedded_file_path=None,
    )
    assert meta_tg_swap.title == "Kadavule Vidai"
    assert meta_tg_swap.artist == "Anirudh Ravichander"

    # 3. Without caption or telegram_title, known Tamil composer in 2-part title position swaps safely
    meta_comp_2 = resolve_metadata(
        filename="Munbe Vaa - A. R. Rahman.mp3",
        embedded_file_path=None,
    )
    assert meta_comp_2.title == "Munbe Vaa"
    assert meta_comp_2.artist == "A. R. Rahman"

    # 4. 3-part "Album - Title - Composer" rotates cleanly
    meta_comp_3 = resolve_metadata(
        filename="Coolie - Powerhouse - Anirudh Ravichander.mp3",
        embedded_file_path=None,
    )
    assert meta_comp_3.title == "Powerhouse"
    assert meta_comp_3.artist == "Anirudh Ravichander"
    assert meta_comp_3.album == "Coolie"

    # 5. Normal "Composer - Title" filename stays untouched
    meta_normal = resolve_metadata(
        filename="Anirudh Ravichander - Monica.mp3",
        embedded_file_path=None,
    )
    assert meta_normal.title == "Monica"
    assert meta_normal.artist == "Anirudh Ravichander"

    # 6. Extension MIME wins over generic audio/mpeg fallback for non-MP3 formats
    assert guess_mime_type("Naa Ready.flac", "audio/mpeg") == "audio/flac"
    assert guess_mime_type("Hukum.m4a", "audio/mpeg") == "audio/mp4"
    assert guess_mime_type("Song.opus", "audio/mpeg") == "audio/opus"
    assert guess_mime_type("Song.mp3", "audio/mpeg") == "audio/mpeg"
