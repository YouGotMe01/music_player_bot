import { useEffect, useState } from "react";
import { Play, Shuffle } from "lucide-react";
import { api } from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { SongTable } from "../components/SongTable";
import { usePlayer } from "../context/PlayerContext";

export function FavoritesPage({ onToggleFavorite, onAddToPlaylistClick, refreshKey }) {
  const { playPlaylist } = usePlayer();
  const [songs, setSongs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    api
      .getFavorites()
      .then((res) => {
        if (active) setSongs(res || []);
      })
      .catch((err) => {
        if (active) setError(err.message || "Failed to load favorites");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [refreshKey]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Favorites</h1>
          <p className="page-subtitle">{songs.length} liked tracks</p>
        </div>

        <div style={{ display: "flex", gap: 10 }}>
          <button
            type="button"
            className="btn-primary"
            disabled={songs.length === 0}
            onClick={() => playPlaylist(songs, { shuffle: false })}
          >
            <Play size={16} fill="currentColor" />
            Play
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={songs.length === 0}
            onClick={() => playPlaylist(songs, { shuffle: true })}
          >
            <Shuffle size={15} />
            Shuffle
          </button>
        </div>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {loading ? (
        <div className="skeleton-row" />
      ) : songs.length === 0 ? (
        <EmptyState
          title="No favorite tracks yet"
          description="Click the heart icon on any song to save it to your Favorites."
        />
      ) : (
        <SongTable
          songs={songs}
          onToggleFavorite={(s) =>
            onToggleFavorite(s, (updated) => {
              if (!updated.is_favorite) {
                setSongs((prev) => prev.filter((x) => x.id !== updated.id));
              }
            })
          }
          onAddToPlaylistClick={onAddToPlaylistClick}
        />
      )}
    </div>
  );
}
