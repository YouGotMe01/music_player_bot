import { useEffect, useState } from "react";
import { Copy, Edit2, Heart, Play, Shuffle, Trash2 } from "lucide-react";
import { api } from "../api/client";
import { PlaylistArtwork } from "../components/ArtworkImage";
import { EmptyState } from "../components/EmptyState";
import { CreatePlaylistModal } from "../components/PlaylistModal";
import { SongTable } from "../components/SongTable";
import { usePlayer } from "../context/PlayerContext";

export function PlaylistDetailPage({
  playlistId,
  onToggleFavorite,
  onPlaylistChanged,
  onPlaylistPlayed,
  onTogglePlaylistFavorite,
  onNavigate,
}) {
  const { playPlaylist } = usePlayer();
  const [playlist, setPlaylist] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState(false);

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api.getPlaylist(playlistId);
      setPlaylist(data);
    } catch (err) {
      setError(err.message || "Playlist not found");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [playlistId]);

  const handleRename = async (name, description) => {
    await api.updatePlaylist(playlistId, { name, description });
    await load();
    onPlaylistChanged();
  };

  const handleRemoveSong = async (songId) => {
    const updated = await api.removeSongFromPlaylist(playlistId, songId);
    setPlaylist(updated);
    onPlaylistChanged();
  };

  const handleMoveSong = async (fromIdx, toIdx) => {
    if (!playlist) return;
    const ids = playlist.songs.map((s) => s.id);
    const [moved] = ids.splice(fromIdx, 1);
    ids.splice(toIdx, 0, moved);
    const updated = await api.reorderPlaylist(playlistId, ids);
    setPlaylist(updated);
  };

  const handleDuplicate = async () => {
    const copy = await api.duplicatePlaylist(playlistId);
    onPlaylistChanged();
    onNavigate(`playlist:${copy.id}`);
  };

  const handleDelete = async () => {
    await api.deletePlaylist(playlistId);
    onPlaylistChanged();
    onNavigate("playlists");
  };

  if (loading) return <div className="skeleton-row" />;
  if (error || !playlist) return <div className="error-banner">{error || "Playlist not found"}</div>;

  const isAuto = Boolean(playlist.auto_key);

  return (
    <div>
      <div className="page-header">
        <div style={{ display: "flex", alignItems: "center", gap: 16, minWidth: 0 }}>
          {(playlist.has_cover_image || playlist.cover_song_id) && (
            <div style={{ width: 84, height: 84, flexShrink: 0, borderRadius: 10, overflow: "hidden" }}>
              <PlaylistArtwork playlist={playlist} size={84} />
            </div>
          )}
          <div style={{ minWidth: 0 }}>
            <h1 className="page-title">{playlist.name}</h1>
            <p className="page-subtitle">
              {playlist.description ? `${playlist.description} · ` : ""}
              {playlist.songs.length} tracks
            </p>
          </div>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn-primary"
            disabled={playlist.songs.length === 0}
            onClick={() => {
              playPlaylist(playlist.songs, {
                shuffle: false,
                playlistId: playlist.id,
                contextName: playlist.name,
              });
              onPlaylistPlayed?.(playlist.id);
            }}
          >
            <Play size={16} fill="currentColor" />
            Play
          </button>
          <button
            type="button"
            className="btn-secondary"
            disabled={playlist.songs.length === 0}
            onClick={() => {
              playPlaylist(playlist.songs, {
                shuffle: true,
                playlistId: playlist.id,
                contextName: playlist.name,
              });
              onPlaylistPlayed?.(playlist.id);
            }}
          >
            <Shuffle size={15} />
            Shuffle
          </button>
          {!isAuto && (
            <button type="button" className="btn-secondary" onClick={() => setEditing(true)}>
              <Edit2 size={14} />
              Rename
            </button>
          )}
          {isAuto && onTogglePlaylistFavorite && (
            <button
              type="button"
              className={playlist.is_favorite ? "btn-primary" : "btn-secondary"}
              onClick={async () => {
                const updated = await onTogglePlaylistFavorite(playlist);
                if (updated) {
                  setPlaylist((prev) => (prev ? { ...prev, is_favorite: updated.is_favorite } : prev));
                }
              }}
            >
              <Heart size={14} fill={playlist.is_favorite ? "currentColor" : "none"} />
              {playlist.is_favorite ? "Favorited Composer" : "Favorite Composer"}
            </button>
          )}
          <button type="button" className="btn-secondary" onClick={handleDuplicate}>
            <Copy size={14} />
            {isAuto ? "Save Copy" : "Duplicate"}
          </button>
          {!isAuto && (
            <button type="button" className="btn-danger" onClick={handleDelete}>
              <Trash2 size={14} />
              Delete
            </button>
          )}
        </div>
      </div>

      {playlist.songs.length === 0 ? (
        <EmptyState
          title="This playlist is empty"
          description="Use the + button on any track in Your Library or Search to add songs here."
        />
      ) : (
        <SongTable
          songs={playlist.songs}
          onToggleFavorite={(s) =>
            onToggleFavorite(s, (updated) =>
              setPlaylist((prev) => ({
                ...prev,
                songs: prev.songs.map((x) => (x.id === updated.id ? updated : x)),
              }))
            )
          }
          onRemoveFromPlaylist={isAuto ? null : handleRemoveSong}
          onMoveSong={isAuto ? null : handleMoveSong}
          onTrackPlay={() => onPlaylistPlayed?.(playlist.id)}
          playbackContext={{ playlistId: playlist.id, name: playlist.name }}
        />
      )}

      {editing && (
        <CreatePlaylistModal
          initial={playlist}
          onClose={() => setEditing(false)}
          onSubmit={handleRename}
        />
      )}
    </div>
  );
}
