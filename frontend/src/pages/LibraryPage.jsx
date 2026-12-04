import { useEffect, useState } from "react";
import { Play, Shuffle } from "lucide-react";
import { api } from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { SongTable } from "../components/SongTable";
import { usePlayer } from "../context/PlayerContext";

export function LibraryPage({ onToggleFavorite, onAddToPlaylistClick, refreshKey }) {
  const { playPlaylist } = usePlayer();
  const [songs, setSongs] = useState([]);
  const [total, setTotal] = useState(0);
  const [sort, setSort] = useState("recent");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const limit = 50;

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    api
      .getLibrary({ sort, limit, offset })
      .then((res) => {
        if (!active) return;
        setSongs(res.items || []);
        setTotal(res.total || 0);
      })
      .catch((err) => {
        if (!active) return;
        setError(err.message || "Failed to load library");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [sort, offset, refreshKey]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Your Library</h1>
          <p className="page-subtitle">{total} available tracks</p>
        </div>

        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }}>
          <select
            aria-label="Sort songs"
            className="input-field"
            style={{ width: "auto", padding: "8px 12px" }}
            value={sort}
            onChange={(e) => {
              setSort(e.target.value);
              setOffset(0);
            }}
          >
            <option value="recent">Recently Added</option>
            <option value="title">Title (A–Z)</option>
            <option value="artist">Artist (A–Z)</option>
            <option value="album">Album (A–Z)</option>
          </select>

          <button
            type="button"
            className="btn-primary"
            disabled={songs.length === 0}
            onClick={() => playPlaylist(songs, { shuffle: false })}
          >
            <Play size={16} fill="currentColor" />
            Play All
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
        <div>
          <div className="skeleton-row" />
          <div className="skeleton-row" />
          <div className="skeleton-row" />
        </div>
      ) : songs.length === 0 ? (
        <EmptyState
          title="No songs indexed yet"
          description="Sync a Telegram channel in Settings to populate your library."
        />
      ) : (
        <>
          <SongTable
            songs={songs}
            onToggleFavorite={(s) =>
              onToggleFavorite(s, (updated) =>
                setSongs((prev) => prev.map((x) => (x.id === updated.id ? updated : x)))
              )
            }
            onAddToPlaylistClick={onAddToPlaylistClick}
          />
          {total > limit && (
            <div style={{ display: "flex", alignItems: "center", gap: 12, marginTop: 18 }}>
              <button
                type="button"
                className="btn-secondary"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - limit))}
              >
                Previous
              </button>
              <span style={{ fontSize: 13, color: "var(--text-secondary)" }}>
                Page {Math.floor(offset / limit) + 1} of {Math.ceil(total / limit)}
              </span>
              <button
                type="button"
                className="btn-secondary"
                disabled={offset + limit >= total}
                onClick={() => setOffset(offset + limit)}
              >
                Next
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
