"""E2E test server: runs FastAPI + SQLite + MockTelegramProvider + built React frontend."""

from __future__ import annotations

import math
import os
from pathlib import Path
import struct
import sys
import tempfile

import uvicorn

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.config import Settings
from app.main import create_app
from app.security import hash_password
from app.services.telegram_client import TelegramMediaInfo
from tests.conftest import MockChannel, MockTelegramProvider


def make_wav_bytes(duration_sec: float = 4.0, freq_hz: float = 440.0, sample_rate: int = 8000) -> bytes:
    """Generate a valid playable PCM WAV audio buffer."""
    num_samples = int(duration_sec * sample_rate)
    data_size = num_samples * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,  # PCM
        1,  # mono
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    samples = bytearray()
    for i in range(num_samples):
        val = int(12000 * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate)))
        samples.extend(struct.pack("<h", val))
    return header + bytes(samples)


def build_e2e_app():
    tmp_dir = Path(tempfile.mkdtemp(prefix="wv_e2e_"))
    dist_dir = ROOT_DIR / "frontend" / "dist"
    settings = Settings(
        app_secret_key="e2e-test-secret-key",
        app_username="admin",
        app_password_hash=hash_password("password123"),
        database_url=f"sqlite:///{tmp_dir / 'e2e.db'}",
        cache_directory=str(tmp_dir / "cache"),
        cache_max_size_gb=0.05,
        telegram_channel_ids="-100999",
        cookie_secure=False,
        sync_interval_minutes=0,
        frontend_dist_dir=str(dist_dir),
    )

    wav1 = make_wav_bytes(duration_sec=5.0, freq_hz=440.0)
    wav2 = make_wav_bytes(duration_sec=5.0, freq_hz=523.25)
    wav3 = make_wav_bytes(duration_sec=5.0, freq_hz=659.25)

    tg = MockTelegramProvider()
    tg.add_channel(
        MockChannel(
            chat_id=-100999,
            title="E2E Music Channel",
            messages={
                1: TelegramMediaInfo(
                    message_id=1,
                    chat_id=-100999,
                    is_audio=True,
                    file_id="e2e_f1",
                    file_unique_id="e2e_u1",
                    file_name="01 - Midnight Runners - Neon Horizon.wav",
                    title="Neon Horizon",
                    performer="Midnight Runners",
                    duration=5,
                    file_size=len(wav1),
                    mime_type="audio/wav",
                ),
                2: TelegramMediaInfo(
                    message_id=2,
                    chat_id=-100999,
                    is_audio=True,
                    file_id="e2e_f2",
                    file_unique_id="e2e_u2",
                    file_name="02 - Solar Echo - Starlight.wav",
                    title="Starlight",
                    performer="Solar Echo",
                    duration=5,
                    file_size=len(wav2),
                    mime_type="audio/wav",
                ),
                3: TelegramMediaInfo(
                    message_id=3,
                    chat_id=-100999,
                    is_audio=True,
                    file_id="e2e_f3",
                    file_unique_id="e2e_u3",
                    file_name="03 - Velvet Coast - Ocean Breeze.wav",
                    title="Ocean Breeze",
                    performer="Velvet Coast",
                    duration=5,
                    file_size=len(wav3),
                    mime_type="audio/wav",
                ),
            },
            payloads={1: wav1, 2: wav2, 3: wav3},
        )
    )
    return create_app(settings=settings, telegram_provider=tg)


app = build_e2e_app()

if __name__ == "__main__":
    port = int(os.environ.get("E2E_PORT", "18765"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
