import { useState } from "react";
import { Heart, Search, X } from "lucide-react";

export function CreatePlaylistModal({ initial = null, onClose, onSubmit }) {
  const [name, setName] = useState(initial ? initial.name : "");
  const [description, setDescription] = useState(initial ? initial.description : "");
  const [saving, setSaving] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!name.trim()) return;
    setSaving(true);
    try {
      await onSubmit(name.trim(), description.trim());
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label={initial ? "Rename playlist" : "Create playlist"}>
      <form className="modal-card" onSubmit={handleSubmit}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h3 style={{ margin: 0 }}>{initial ? "Edit Playlist" : "New Playlist"}</h3>
          <button type="button" className="icon-btn" aria-label="Close modal" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="playlist-name-input">
            Playlist Name
          </label>
          <input
            id="playlist-name-input"
            className="input-field"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. Late Night Synth"
            required
            autoFocus
          />
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="playlist-desc-input">
            Description (optional)
          </label>
          <input
            id="playlist-desc-input"
            className="input-field"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Notes about this collection"
          />
        </div>

        <div className="modal-actions">
          <button type="button" className="btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button type="submit" className="btn-primary" disabled={saving || !name.trim()}>
            {saving ? "Saving..." : initial ? "Save" : "Create"}
          </button>
        </div>
      </form>
    </div>
  );
}

export function AddToPlaylistModal({ song, playlists, onSelect, onCreateNew, onClose }) {
  if (!song) return null;
  const customPlaylists = playlists.filter((pl) => !pl.auto_key);

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Add to playlist">
      <div className="modal-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h3 style={{ margin: 0, fontSize: 17 }}>Add &ldquo;{song.title}&rdquo; to Playlist</h3>
          <button type="button" className="icon-btn" aria-label="Close modal" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        {customPlaylists.length === 0 ? (
          <p style={{ color: "var(--text-secondary)", fontSize: 14, margin: "4px 0" }}>
            You haven&apos;t created any custom playlists yet.
          </p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 260, overflowY: "auto" }}>
            {customPlaylists.map((pl) => (
              <button
                key={pl.id}
                type="button"
                className="btn-secondary"
                style={{ justifyContent: "space-between", borderRadius: 6, padding: "10px 12px" }}
                onClick={() => onSelect(pl.id, song.id)}
              >
                <span>{pl.name}</span>
                <span style={{ color: "var(--text-secondary)", fontSize: 12 }}>
                  {pl.song_count} tracks
                </span>
              </button>
            ))}
          </div>
        )}

        <div className="modal-actions">
          <button type="button" className="btn-secondary" onClick={onCreateNew}>
            + New Playlist
          </button>
          <button type="button" className="btn-secondary" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}

export function FavoriteComposersModal({ composers, onToggleFavorite, onClose }) {
  const [filter, setFilter] = useState("");
  const needle = filter.trim().toLowerCase();
  const visible = composers.filter((c) => !needle || c.name.toLowerCase().includes(needle));

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Favorite composers"
    >
      <div className="modal-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h3 style={{ margin: 0, fontSize: 17 }}>Favorite Composers</h3>
          <button type="button" className="icon-btn" aria-label="Close modal" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        <p style={{ margin: 0, fontSize: 12.5, color: "var(--text-secondary)" }}>
          Tap composers to pin them first on your Home screen.
        </p>

        <div className="search-input-row">
          <Search size={15} className="search-icon" />
          <input
            type="text"
            className="search-input"
            aria-label="Filter composers"
            placeholder="Search composers..."
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            autoFocus
          />
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 280, overflowY: "auto" }}>
          {visible.length === 0 ? (
            <div style={{ padding: 12, fontSize: 13, color: "var(--text-secondary)" }}>
              No matching composers found.
            </div>
          ) : (
            visible.map((pl) => (
              <button
                key={pl.id}
                type="button"
                className="btn-secondary"
                aria-label={pl.is_favorite ? `Remove ${pl.name} from favorites` : `Add ${pl.name} to favorites`}
                style={{
                  justifyContent: "space-between",
                  borderRadius: 8,
                  padding: "10px 12px",
                  borderColor: pl.is_favorite ? "rgba(29, 185, 84, 0.5)" : undefined,
                  backgroundColor: pl.is_favorite ? "rgba(29, 185, 84, 0.12)" : undefined,
                }}
                onClick={() => onToggleFavorite(pl)}
              >
                <span style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
                  <Heart
                    size={15}
                    color={pl.is_favorite ? "var(--accent)" : "var(--text-secondary)"}
                    fill={pl.is_favorite ? "var(--accent)" : "none"}
                  />
                  <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {pl.name}
                  </span>
                </span>
                <span style={{ color: "var(--text-secondary)", fontSize: 12, flexShrink: 0 }}>
                  {pl.song_count} tracks
                </span>
              </button>
            ))
          )}
        </div>

        <div className="modal-actions">
          <button type="button" className="btn-primary" onClick={onClose}>
            Done
          </button>
        </div>
      </div>
    </div>
  );
}
