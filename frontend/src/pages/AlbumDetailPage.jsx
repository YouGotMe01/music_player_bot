import { useEffect, useState } from "react";
import { ArrowLeft, Disc3, Play, Shuffle } from "lucide-react";
import { api } from "../api/client";
import { ArtworkImage } from "../components/ArtworkImage";
import { EmptyState } from "../components/EmptyState";
import { SongTable } from "../components/SongTable";
import { usePlayer } from "../context/PlayerContext";
import { formatTime } from "../utils/format";

export function AlbumDetailPage({
  albumName,
  onToggleFavorite,
  onAddToPlaylistClick,
  onNavigate,
}) {
  const { playPlaylist } = usePlayer();
  const [album, setAlbum] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    api
      .getAlbumDetail(albumName)
      .then((data) => {
        if (active) setAlbum(data);
      })
      .catch((err) => {
        if (active) setError(err.message || "Album not found");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [albumName]);

  if (loading) return <div className="skeleton-row" />;
  if (error || !album) return <div className="error-banner">{error || "Album not found"}</div>;

  return (
    <div>
      <button
        type="button"
        className="section-link-btn"
        style={{ display: "inline-flex", alignItems: "center", gap: 6, marginBottom: 10 }}
        onClick={() => onNavigate("search")}
      >
        <ArrowLeft size={14} />
        Back to Search
      </button>

      <div className="page-header">
        <div style={{ display: "flex", alignItems: "center", gap: 14, minWidth: 0 }}>
          <div className="album-detail-cover">
            {album.cover_song_id ? (
              <ArtworkImage
                song={{ id: album.cover_song_id, title: album.name, has_artwork: true }}
                size={72}
              />
            ) : (
              <div className="artwork-box" aria-hidden="true">
                <Disc3 size={28} />
              </div>
            )}
          </div>
          <div style={{ minWidth: 0 }}>
            <h1 className="page-title">{album.name}</h1>
            <p className="page-subtitle">
              {album.subtitle ? `${album.subtitle} · ` : ""}
              {album.song_count} tracks
              {album.total_duration_seconds > 0
                ? ` · ${formatTime(album.total_duration_seconds)}`
                : ""}
            </p>
          </div>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn-primary"
            disabled={album.songs.length === 0}
            onClick={() =>
              playPlaylist(album.songs, { shuffle: false, contextName: album.name })
            }
          >
            <Play size={16} fill="currentColor" />
            Play Album
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={album.songs.length === 0}
            onClick={() =>
              playPlaylist(album.songs, { shuffle: true, contextName: album.name })
            }
          >
            <Shuffle size={15} />
            Shuffle
          </button>
        </div>
      </div>

      {album.songs.length === 0 ? (
        <EmptyState title="No tracks available in this album" description="" />
      ) : (
        <SongTable
          songs={album.songs}
          onToggleFavorite={(s) =>
            onToggleFavorite(s, (updated) =>
              setAlbum((prev) => ({
                ...prev,
                songs: prev.songs.map((x) => (x.id === updated.id ? updated : x)),
              }))
            )
          }
          onAddToPlaylistClick={onAddToPlaylistClick}
          playbackContext={{ name: album.name }}
        />
      )}
    </div>
  );
}
