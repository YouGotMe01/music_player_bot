import { useEffect, useState } from "react";
import { Play, RefreshCw } from "lucide-react";
import { api } from "../api/client";
import { ArtworkImage } from "../components/ArtworkImage";
import { EmptyState } from "../components/EmptyState";
import { SongTable } from "../components/SongTable";
import { usePlayer } from "../context/PlayerContext";

export function HomePage({ onToggleFavorite, onAddToPlaylistClick, onNavigate, refreshKey }) {
  const { playSong } = usePlayer();
  const [recentAdded, setRecentAdded] = useState([]);
  const [recentPlayed, setRecentPlayed] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    Promise.all([api.getRecentlyAdded(12), api.getHistory({ limit: 10, unique: true })])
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
  }, [refreshKey]);

  const handleSyncNow = async () => {
    try {
      await api.triggerSync({ fullRescan: false, wait: true });
      const added = await api.getRecentlyAdded(12);
      setRecentAdded(added || []);
    } catch (err) {
      setError(err.message || "Sync failed");
    }
  };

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
          <p className="page-subtitle">Recently played &amp; newly indexed tracks</p>
        </div>
        <button type="button" className="btn-secondary" onClick={handleSyncNow}>
          <RefreshCw size={15} />
          Sync Library
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {recentPlayed.length > 0 && (
        <section className="section-block">
          <h2 className="section-title">Recently Played</h2>
          <div className="card-grid">
            {recentPlayed.slice(0, 6).map((song) => (
              <div key={song.id} className="media-card">
                <div className="media-card-art-wrap">
                  <ArtworkImage song={song} size={140} />
                  <button
                    type="button"
                    className="media-card-play"
                    aria-label={`Play ${song.title}`}
                    onClick={() => playSong(song, recentPlayed)}
                  >
                    <Play size={18} fill="currentColor" style={{ marginLeft: 2 }} />
                  </button>
                </div>
                <div className="media-card-title">{song.title}</div>
                <div className="media-card-subtitle">{song.artist}</div>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="section-block">
        <h2 className="section-title">Recently Added</h2>
        {recentAdded.length === 0 ? (
          <EmptyState
            title="Your music vault is empty"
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
    </div>
  );
}
