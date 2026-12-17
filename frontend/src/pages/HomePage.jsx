import { useEffect, useState } from "react";
import { Disc3, Heart, ListMusic, Play, RefreshCw } from "lucide-react";
import { api } from "../api/client";
import { ArtworkImage } from "../components/ArtworkImage";
import { EmptyState } from "../components/EmptyState";
import { FavoriteComposersModal } from "../components/PlaylistModal";
import { SongTable } from "../components/SongTable";
import { usePlayer } from "../context/PlayerContext";
import { selectComposerPlaylists, selectHomePlaylists } from "../utils/playerLogic";

function QuickPlaylistTile({
  playlist,
  FallbackIcon = ListMusic,
  busy = false,
  showFavoriteControl = false,
  onOpen,
  onPlay,
  onToggleFavorite,
}) {
  return (
    <div className={`playlist-quick-card ${playlist.is_favorite && showFavoriteControl ? "favorite" : ""}`}>
      <button type="button" className="playlist-quick-main" onClick={onOpen}>
        <div className="playlist-quick-art">
          {playlist.cover_song_id ? (
            <ArtworkImage
              song={{ id: playlist.cover_song_id, title: playlist.name, has_artwork: true }}
              size={48}
            />
          ) : (
            <div className="artwork-box" aria-hidden="true">
              <FallbackIcon size={18} />
            </div>
          )}
        </div>
        <div className="playlist-quick-meta">
          <span className="playlist-quick-title">{playlist.name}</span>
          <span className="playlist-quick-sub">
            {playlist.song_count} tracks
            {showFavoriteControl && playlist.is_favorite ? " · ★ Favorite" : ""}
          </span>
        </div>
      </button>

      {showFavoriteControl && onToggleFavorite && (
        <button
          type="button"
          className={`playlist-quick-fav ${playlist.is_favorite ? "active" : ""}`}
          aria-label={
            playlist.is_favorite
              ? `Remove ${playlist.name} from favorite composers`
              : `Add ${playlist.name} to favorite composers`
          }
          title={playlist.is_favorite ? "Remove favorite composer" : "Add to favorite composers"}
          onClick={onToggleFavorite}
        >
          <Heart size={13} fill={playlist.is_favorite ? "currentColor" : "none"} />
        </button>
      )}

      <button
        type="button"
        className="playlist-quick-play"
        disabled={playlist.song_count === 0 || busy}
        aria-label={`Play playlist ${playlist.name}`}
        onClick={onPlay}
      >
        <Play size={14} fill="currentColor" style={{ marginLeft: 1 }} />
      </button>
    </div>
  );
}

export function HomePage({
  playlists = [],
  onToggleFavorite,
  onAddToPlaylistClick,
  onPlaylistPlayed,
  onTogglePlaylistFavorite,
  onRefreshPlaylists,
  onNavigate,
  refreshKey,
}) {
  const { currentSong, playSong, playPlaylist } = usePlayer();
  const [recentAdded, setRecentAdded] = useState([]);
  const [recentPlayed, setRecentPlayed] = useState([]);
  const [loading, setLoading] = useState(true);
  const [playingPlaylistId, setPlayingPlaylistId] = useState(null);
  const [favoritesModalOpen, setFavoritesModalOpen] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    Promise.all([
      api.getRecentlyAdded(12),
      api.getHistory({ limit: 10, unique: true }),
      onRefreshPlaylists ? onRefreshPlaylists() : Promise.resolve(),
    ])
      .then(([added, hist]) => {
        if (!active) return;
        setRecentAdded(added || []);
        setRecentPlayed((hist || []).map((h) => h.song));
      })
      .catch((err) => {
        if (!active) return;
        setError(err.message || "Failed to load home library");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [refreshKey, onRefreshPlaylists]);

  const handleSyncNow = async () => {
    try {
      await api.triggerSync({ fullRescan: false, wait: true });
      const added = await api.getRecentlyAdded(12);
      setRecentAdded(added || []);
      await onRefreshPlaylists?.();
    } catch (err) {
      setError(err.message || "Sync failed");
    }
  };

  const handlePlayPlaylist = async (pl) => {
    if (!pl || pl.song_count === 0 || playingPlaylistId === pl.id) return;
    setPlayingPlaylistId(pl.id);
    try {
      const detail = await api.getPlaylist(pl.id);
      if (detail?.songs?.length > 0) {
        playPlaylist(detail.songs, {
          shuffle: false,
          playlistId: pl.id,
          contextName: pl.name,
        });
        onPlaylistPlayed?.(pl.id);
      } else {
        onNavigate(`playlist:${pl.id}`);
      }
    } catch (err) {
      setError(err.message || "Failed to play playlist");
    } finally {
      setPlayingPlaylistId(null);
    }
  };

  const handleToggleComposerFav = async (pl) => {
    if (!onTogglePlaylistFavorite) return;
    try {
      await onTogglePlaylistFavorite(pl);
    } catch (err) {
      setError(err.message || "Failed to update favorite composer");
    }
  };

  const homePlaylists = selectHomePlaylists(playlists, 6);
  const composerPlaylists = selectComposerPlaylists(playlists, 8);
  const allComposerPlaylists = selectComposerPlaylists(playlists, 200);

  if (loading) {
    return (
      <div>
        <div className="page-header">
          <h1 className="page-title">Home</h1>
        </div>
        <div className="skeleton-row" />
        <div className="skeleton-row" />
        <div className="skeleton-row" />
      </div>
    );
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Home</h1>
          <p className="page-subtitle">
            Recently played playlists, recent songs &amp; music directors
          </p>
        </div>
        <button type="button" className="btn-secondary" onClick={handleSyncNow}>
          <RefreshCw size={15} />
          Sync Library
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {homePlaylists.length > 0 && (
        <section className="section-block" data-testid="home-playlists-section">
          <div className="section-header-row">
            <h2 className="section-title">Recently Played Playlists</h2>
            <button
              type="button"
              className="section-link-btn"
              onClick={() => onNavigate("playlists")}
            >
              All playlists
            </button>
          </div>
          <div className="playlist-quick-grid">
            {homePlaylists.map((pl) => (
              <QuickPlaylistTile
                key={pl.id}
                playlist={pl}
                FallbackIcon={ListMusic}
                busy={playingPlaylistId === pl.id}
                onOpen={() => onNavigate(`playlist:${pl.id}`)}
                onPlay={() => handlePlayPlaylist(pl)}
              />
            ))}
          </div>
        </section>
      )}

      {recentPlayed.length > 0 && (
        <section className="section-block" data-testid="home-recent-songs-section">
          <h2 className="section-title">Recent Songs</h2>
          <div className="recent-songs-grid">
            {recentPlayed.slice(0, 6).map((song) => {
              const isCurrent = currentSong?.id === song.id;
              return (
                <button
                  key={song.id}
                  type="button"
                  className={`recent-song-card ${isCurrent ? "playing" : ""}`}
                  aria-label={`Play ${song.title}`}
                  onClick={() => playSong(song, recentPlayed)}
                >
                  <div className="recent-song-art-wrap">
                    <ArtworkImage song={song} size={96} />
                    <span className="recent-song-play" aria-hidden="true">
                      <Play size={12} fill="currentColor" style={{ marginLeft: 1 }} />
                    </span>
                  </div>
                  <div className="recent-song-title">{song.title}</div>
                  <div className="recent-song-artist">{song.artist}</div>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {composerPlaylists.length > 0 && (
        <section className="section-block" data-testid="home-composer-playlists-section">
          <div className="section-header-row">
            <h2 className="section-title">Composers &amp; Music Directors</h2>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <button
                type="button"
                className="section-link-btn section-fav-btn"
                aria-label="Add favorite composers"
                onClick={() => setFavoritesModalOpen(true)}
              >
                <Heart size={12} />
                <span>+ Favorite</span>
              </button>
              <button
                type="button"
                className="section-link-btn"
                onClick={() => onNavigate("playlists")}
              >
                View all
              </button>
            </div>
          </div>
          <div className="playlist-quick-grid">
            {composerPlaylists.map((pl) => (
              <QuickPlaylistTile
                key={pl.id}
                playlist={pl}
                FallbackIcon={Disc3}
                busy={playingPlaylistId === pl.id}
                showFavoriteControl={true}
                onOpen={() => onNavigate(`playlist:${pl.id}`)}
                onPlay={() => handlePlayPlaylist(pl)}
                onToggleFavorite={() => handleToggleComposerFav(pl)}
              />
            ))}
          </div>
        </section>
      )}

      <section className="section-block">
        <h2 className="section-title">Recently Added</h2>
        {recentAdded.length === 0 ? (
          <EmptyState
            title="Your music library is empty"
            description="Upload audio files to your configured private Telegram channel and click Sync Library."
            action={
              <button type="button" className="btn-primary" onClick={() => onNavigate("settings")}>
                Check Telegram Settings
              </button>
            }
          />
        ) : (
          <SongTable
            songs={recentAdded}
            onToggleFavorite={(s) =>
              onToggleFavorite(s, (updated) =>
                setRecentAdded((prev) => prev.map((x) => (x.id === updated.id ? updated : x)))
              )
            }
            onAddToPlaylistClick={onAddToPlaylistClick}
          />
        )}
      </section>

      {favoritesModalOpen && (
        <FavoriteComposersModal
          composers={allComposerPlaylists}
          onToggleFavorite={handleToggleComposerFav}
          onClose={() => setFavoritesModalOpen(false)}
        />
      )}
    </div>
  );
}
