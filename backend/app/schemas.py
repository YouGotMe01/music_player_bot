"""Pydantic schemas for REST API requests and responses."""

from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class AuthUserResponse(BaseModel):
    username: str
    authenticated: bool = True


class SongOut(BaseModel):
    id: int
    telegram_chat_id: int
    telegram_message_id: int
    filename: str
    title: str
    artist: str
    album: str
    composer: Optional[str] = None
    duration: Optional[int] = None
    file_size: Optional[int] = None
    mime_type: Optional[str] = None
    audio_codec: Optional[str] = None
    has_artwork: bool = False
    indexed_at: datetime
    is_available: bool
    is_favorite: bool = False

    model_config = {"from_attributes": True}


class PaginatedSongsResponse(BaseModel):
    items: List[SongOut]
    total: int
    limit: int
    offset: int


class LibraryStatsResponse(BaseModel):
    total_songs: int
    available_songs: int
    unavailable_songs: int
    total_playlists: int
    total_favorites: int
    total_duration_seconds: int
    total_size_bytes: int


class SyncRequest(BaseModel):
    full_rescan: bool = False


class SyncProgressResponse(BaseModel):
    is_running: bool
    mode: str
    current_channel: Optional[str] = None
    processed_messages: int
    total_messages: int
    added: int
    updated: int
    duplicates_skipped: int
    non_audio_skipped: int
    deleted_marked: int
    errors: int
    last_error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None


class PlaylistCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)


class PlaylistUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=1000)


class PlaylistAddSongRequest(BaseModel):
    song_id: int = Field(gt=0)


class PlaylistReorderRequest(BaseModel):
    song_ids: List[int] = Field(min_length=1)


class PlaylistOut(BaseModel):
    id: int
    name: str
    description: str
    auto_key: Optional[str] = None
    is_favorite: bool = False
    song_count: int = 0
    cover_song_id: Optional[int] = None
    has_cover_image: bool = False
    last_played_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class PlaylistDetailOut(PlaylistOut):
    songs: List[SongOut] = Field(default_factory=list)


class AlbumOut(BaseModel):
    name: str
    subtitle: str = ""
    song_count: int = 0
    total_duration_seconds: int = 0
    cover_song_id: Optional[int] = None


class AlbumDetailOut(AlbumOut):
    songs: List[SongOut] = Field(default_factory=list)


class HistoryCreateRequest(BaseModel):
    song_id: int = Field(gt=0)
    completed: bool = False


class HistoryEntryOut(BaseModel):
    id: int
    played_at: datetime
    completed: bool
    song: SongOut


class PlaybackStateUpdateRequest(BaseModel):
    queue_song_ids: List[int] = Field(default_factory=list, max_length=500)
    original_queue_song_ids: List[int] = Field(default_factory=list, max_length=500)
    current_index: int = Field(default=-1, ge=-1)
    current_song_id: Optional[int] = None
    position_seconds: float = Field(default=0.0, ge=0.0)
    shuffle: bool = False
    repeat_mode: Literal["off", "all", "one"] = "off"
    context_playlist_id: Optional[int] = None
    context_name: Optional[str] = Field(default=None, max_length=255)
    cleared: bool = False


class PlaybackStateOut(BaseModel):
    queue: List[SongOut] = Field(default_factory=list)
    original_queue: List[SongOut] = Field(default_factory=list)
    current_index: int = -1
    position_seconds: float = 0.0
    shuffle: bool = False
    repeat_mode: Literal["off", "all", "one"] = "off"
    context_playlist_id: Optional[int] = None
    context_name: Optional[str] = None
    updated_at: Optional[float] = None


class ChannelStatusOut(BaseModel):
    chat_id: int
    title: str
    username: Optional[str] = None
    accessible: bool
    error: Optional[str] = None


class CacheStatsOut(BaseModel):
    cache_directory: str
    used_bytes: int
    max_bytes: int
    file_count: int
    artwork_bytes: int


class SystemStatusOut(BaseModel):
    app_version: str
    telegram_configured: bool
    telegram_connected: bool
    telegram_mode: str
    telegram_account: Optional[str] = None
    telegram_username: Optional[str] = None
    telegram_error: Optional[str] = None
    channels: List[ChannelStatusOut]
    last_sync_at: Optional[str] = None
    last_sync_status: Optional[str] = None
    sync_progress: SyncProgressResponse
    cache: CacheStatsOut


class DownloadTaskCreateRequest(BaseModel):
    source: Literal["auto", "spotify", "masstamilan", "web"] = "auto"
    query_or_url: str = Field(min_length=1, max_length=1000)
    title: Optional[str] = Field(default=None, max_length=255)
    quality: Literal["auto", "flac", "mp3", "320", "128", "zip", "zip128"] = "auto"
    force: bool = False
    selected_indices: Optional[List[int]] = None


class DownloaderSearchItemOut(BaseModel):
    source: Literal["masstamilan", "web"]
    kind: Literal["album", "song"]
    title: str
    subtitle: str = ""
    target: str
    artist: str = ""
    year: Optional[str] = None
    music_director: Optional[str] = None
    thumbnail_url: Optional[str] = None


class DownloaderSearchResponse(BaseModel):
    query: str
    source_used: Literal["masstamilan", "web", "url"]
    fallback_reason: Optional[str] = None
    detected_url_source: Optional[Literal["spotify", "masstamilan", "web"]] = None
    items: List[DownloaderSearchItemOut] = Field(default_factory=list)


class DownloaderTrackOut(BaseModel):
    index: int
    title: str
    singers: str = ""
    duration_text: str = ""
    target_url: Optional[str] = None
    has_320: bool = False
    has_128: bool = False


class DownloaderAlbumDetailOut(BaseModel):
    source: Literal["masstamilan", "web"]
    title: str
    target_url: str
    artist: str = ""
    year: Optional[str] = None
    music_director: Optional[str] = None
    starring: Optional[str] = None
    cover_url: Optional[str] = None
    track_count: int = 0
    tracks: List[DownloaderTrackOut] = Field(default_factory=list)
    has_zip_320: bool = False
    has_zip_128: bool = False
    quality_options: List[str] = Field(default_factory=list)


class DownloadTaskOut(BaseModel):
    gid: str
    source: str
    query_or_url: str
    title: str
    quality: str
    status: str
    stage: str
    progress_pct: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed_bps: float = 0.0
    eta_seconds: Optional[int] = None
    current_track_name: Optional[str] = None
    current_track_idx: int = 0
    total_tracks: int = 0
    uploaded_tracks: int = 0
    skipped_duplicates: int = 0
    failed_tracks: int = 0
    error_message: Optional[str] = None
    created_at: datetime
    finished_at: Optional[datetime] = None
