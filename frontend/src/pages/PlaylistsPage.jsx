import { Copy, ListMusic, Plus, Trash2 } from "lucide-react";
import { EmptyState } from "../components/EmptyState";

export function PlaylistsPage({
  playlists,
  onOpenPlaylist,
  onCreatePlaylist,
  onDuplicatePlaylist,
  onDeletePlaylist,
}) {
  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Playlists</h1>
          <p className="page-subtitle">{playlists.length} custom playlists</p>
        </div>
        <button type="button" className="btn-primary" onClick={onCreatePlaylist}>
          <Plus size={16} />
          New Playlist
        </button>
      </div>

      {playlists.length === 0 ? (
        <EmptyState
          title="No playlists created"
          description="Organize your Telegram tracks into custom playlists."
          action={
            <button type="button" className="btn-primary" onClick={onCreatePlaylist}>
              Create First Playlist
            </button>
          }
        />
      ) : (
        <div className="card-grid">
          {playlists.map((pl) => (
            <div key={pl.id} className="media-card">
              <button
                type="button"
                style={{ textAlign: "left" }}
                onClick={() => onOpenPlaylist(pl.id)}
              >
                <div
                  className="media-card-art-wrap"
                  style={{ display: "flex", alignItems: "center", justifyContent: "center", marginBottom: 10 }}
                >
                  <ListMusic size={42} color="var(--text-secondary)" />
                </div>
                <div className="media-card-title">{pl.name}</div>
                <div className="media-card-subtitle">{pl.song_count} tracks</div>
              </button>

              <div style={{ display: "flex", gap: 6, marginTop: 4 }}>
                <button
                  type="button"
                  className="btn-secondary"
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  onClick={() => onDuplicatePlaylist(pl.id)}
                >
                  <Copy size={13} />
                  Duplicate
                </button>
                <button
                  type="button"
                  className="btn-danger"
                  style={{ padding: "5px 10px", fontSize: 12 }}
                  aria-label={`Delete ${pl.name}`}
                  onClick={() => onDeletePlaylist(pl.id)}
                >
                  <Trash2 size={13} />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
