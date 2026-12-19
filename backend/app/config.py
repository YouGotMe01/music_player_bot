"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Union

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed application settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Telegram MTProto / Bot settings
    bot_token: str = Field(default="", description="Optional Telegram Bot API token")
    api_id: int = Field(default=0, description="Telegram API ID from my.telegram.org")
    api_hash: str = Field(default="", description="Telegram API Hash from my.telegram.org")
    telegram_session_string: str = Field(
        default="", description="Pyrofork user session string for private channel access"
    )
    telegram_channel_ids: str = Field(
        default="", description="Comma or space-separated channel IDs or usernames"
    )
    admin_user_id: Optional[int] = Field(default=None, description="Optional Telegram admin user ID")
    web_app_url: str = Field(
        default="",
        description="Public HTTPS URL of the Isaimini Web UI for Telegram /open Mini App",
    )
    telegram_proxy: str = Field(
        default="",
        description="Optional SOCKS5/HTTP proxy URL (e.g. socks5://127.0.0.1:1080)",
    )
    telegram_alt_port: bool = Field(
        default=False,
        description="Use Telegram alternate MTProto port (5222) when 443 is blocked",
    )
    telegram_ipv6: bool = Field(default=False, description="Enable IPv6 for Telegram MTProto")

    # Application & Auth settings
    app_secret_key: str = Field(
        default="change-me-in-production-use-64-hex-chars",
        description="Secret key for signing session cookies",
    )
    app_username: str = Field(default="admin", description="Single-user login username")
    app_password_hash: str = Field(
        default="", description="Password hash generated via scripts/hash_password.py"
    )
    session_expire_hours: int = Field(default=168, ge=1, description="Session cookie TTL in hours")
    cookie_secure: bool = Field(
        default=False, description="Set Secure flag on cookies (enable behind HTTPS)"
    )
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173",
        description="Comma-separated allowed CORS origins",
    )

    # Login rate limiting
    login_rate_limit_attempts: int = Field(default=10, ge=1)
    login_rate_limit_window_seconds: int = Field(default=300, ge=10)

    # Storage & Cache settings
    database_url: str = Field(default="sqlite:///./data/music.db")
    cache_directory: str = Field(default="./data/cache")
    cache_max_size_gb: float = Field(default=2.0, gt=0.0)

    # Indexing & Runtime settings
    telegram_concurrency: int = Field(default=2, ge=1, le=8)
    sync_interval_minutes: int = Field(default=15, ge=0)
    keepalive_url: str = Field(
        default="",
        description="URL to ping periodically to prevent VPS idle sleep (defaults to WEB_APP_URL/api/health)",
    )
    keepalive_interval_minutes: int = Field(
        default=15, ge=0, description="Keepalive ping interval in minutes (0 disables)"
    )
    log_level: str = Field(default="INFO")
    app_version: str = Field(default="1.0.0")
    frontend_dist_dir: str = Field(default="")

    # Music Downloader & Bot Uploader settings
    upload_channel_id: str = Field(
        default="",
        description="Target Telegram channel ID or username for bot uploads (defaults to first TELEGRAM_CHANNEL_IDS)",
    )
    bot_allowed_user_ids: str = Field(
        default="",
        description="Comma/space-separated Telegram user IDs allowed to use downloader bot commands",
    )
    download_concurrency: int = Field(default=2, ge=1, le=5)
    upload_concurrency: int = Field(default=1, ge=1, le=3)
    download_prefer_format: str = Field(
        default="flac",
        description="Preferred audio format for Spotify downloads ('flac' or 'mp3')",
    )
    spotify_client_id: str = Field(default="")
    spotify_client_secret: str = Field(default="")
    masstamilan_base_url: str = Field(default="https://www.masstamilan.dev")
    status_update_interval_seconds: int = Field(default=4, ge=2, le=30)
    ytdlp_cookies_file: str = Field(
        default="",
        description="Optional path to Netscape cookies.txt for yt-dlp and spotDL",
    )

    @property
    def parsed_channel_ids(self) -> List[Union[int, str]]:
        """Parse TELEGRAM_CHANNEL_IDS into ints (for numeric IDs) or strings (usernames)."""
        if not self.telegram_channel_ids:
            return []
        raw_items = [
            item.strip()
            for item in self.telegram_channel_ids.replace(",", " ").split()
            if item.strip()
        ]
        result: List[Union[int, str]] = []
        for item in raw_items:
            try:
                result.append(int(item))
            except ValueError:
                result.append(item)
        return result

    @property
    def parsed_proxy(self) -> Optional[dict]:
        """Parse TELEGRAM_PROXY URL into Pyrofork's proxy dict."""
        raw = self.telegram_proxy.strip()
        if not raw:
            return None
        from urllib.parse import urlparse

        parsed = urlparse(raw)
        if not parsed.scheme or not parsed.hostname or not parsed.port:
            return None
        cfg = {
            "scheme": parsed.scheme,
            "hostname": parsed.hostname,
            "port": parsed.port,
        }
        if parsed.username:
            cfg["username"] = parsed.username
        if parsed.password:
            cfg["password"] = parsed.password
        return cfg

    @property
    def parsed_cors_origins(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def async_database_url(self) -> str:
        """Convert standard sqlite:/// URLs to sqlite+aiosqlite:/// for async SQLAlchemy."""
        url = self.database_url.strip()
        if url.startswith("sqlite+aiosqlite://"):
            return url
        if url.startswith("sqlite://"):
            return url.replace("sqlite://", "sqlite+aiosqlite://", 1)
        return url

    @property
    def cache_dir_path(self) -> Path:
        return Path(self.cache_directory)

    @property
    def artwork_dir_path(self) -> Path:
        return self.cache_dir_path / "artwork"

    @property
    def downloads_dir_path(self) -> Path:
        return self.cache_dir_path / "downloads"

    @property
    def cookies_dir_path(self) -> Path:
        return self.cache_dir_path / "cookies"

    @property
    def resolved_cookies_file(self) -> Optional[Path]:
        """Resolve Netscape cookies.txt: explicit env var -> uploaded cache -> root cookies.txt."""
        candidates: List[Path] = []
        explicit = self.ytdlp_cookies_file.strip()
        if explicit:
            candidates.append(Path(explicit).expanduser())
        candidates.append(self.cookies_dir_path / "cookies.txt")
        candidates.append(Path("cookies.txt"))
        repo_root_cookies = Path(__file__).resolve().parents[2] / "cookies.txt"
        candidates.append(repo_root_cookies)

        for path in candidates:
            try:
                if path.is_file() and path.stat().st_size > 0:
                    return path
            except OSError:
                continue
        return None

    @property
    def parsed_upload_channel_id(self) -> Optional[Union[int, str]]:
        """Resolve the target upload channel ID/username, defaulting to first parsed channel."""
        raw = self.upload_channel_id.strip()
        if raw:
            try:
                return int(raw)
            except ValueError:
                return raw
        channels = self.parsed_channel_ids
        return channels[0] if channels else None

    @property
    def parsed_allowed_user_ids(self) -> List[int]:
        """Parse BOT_ALLOWED_USER_IDS, falling back to ADMIN_USER_ID if configured."""
        ids: List[int] = []
        if self.bot_allowed_user_ids.strip():
            for item in self.bot_allowed_user_ids.replace(",", " ").split():
                item = item.strip()
                if not item:
                    continue
                try:
                    uid = int(item)
                    if uid not in ids:
                        ids.append(uid)
                except ValueError:
                    continue
        if self.admin_user_id is not None and self.admin_user_id not in ids:
            ids.append(self.admin_user_id)
        return ids

    @property
    def cache_max_bytes(self) -> int:
        return int(self.cache_max_size_gb * 1024 * 1024 * 1024)

    @property
    def resolved_keepalive_url(self) -> str:
        """Resolve the URL used for periodic keepalive pings."""
        explicit = self.keepalive_url.strip()
        if explicit:
            return explicit
        web_url = self.web_app_url.strip().rstrip("/")
        if web_url:
            return f"{web_url}/api/health"
        return ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
