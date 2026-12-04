import { useState } from "react";
import { X } from "lucide-react";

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

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-label="Add to playlist">
      <div className="modal-card">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h3 style={{ margin: 0, fontSize: 17 }}>Add &ldquo;{song.title}&rdquo; to Playlist</h3>
          <button type="button" className="icon-btn" aria-label="Close modal" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        {playlists.length === 0 ? (
          <p style={{ color: "var(--text-secondary)", fontSize: 14, margin: "4px 0" }}>
            You haven&apos;t created any playlists yet.
          </p>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 6, maxHeight: 260, overflowY: "auto" }}>
            {playlists.map((pl) => (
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
