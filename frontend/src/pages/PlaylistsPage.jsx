import { Copy, Disc3, Heart, ListMusic, Plus, Trash2 } from "lucide-react";
import { ArtworkImage } from "../components/ArtworkImage";
import { EmptyState } from "../components/EmptyState";
import { selectComposerPlaylists } from "../utils/playerLogic";

function PlaylistCardsGrid({
  items,
  isComposerGroup = false,
  onOpenPlaylist,
  onDuplicatePlaylist,
  onDeletePlaylist,
  onTogglePlaylistFavorite,
}) {
  return (
    <div className="card-grid">
      {items.map((pl) => (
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
              {pl.cover_song_id ? (
                <ArtworkImage
                  song={{ id: pl.cover_song_id, title: pl.name, has_artwork: true }}
                  size={140}
                />
              ) : isComposerGroup ? (
                <Disc3 size={42} color="var(--text-secondary)" />
              ) : (
                <ListMusic size={42} color="var(--text-secondary)" />
              )}
            </div>
            <div className="media-card-title">{pl.name}</div>
            <div className="media-card-subtitle">{pl.song_count} tracks</div>
          </button>

          <div style={{ display: "flex", gap: 6, marginTop: 4 }}>
            {isComposerGroup && onTogglePlaylistFavorite && (
              <button
                type="button"
                className={pl.is_favorite ? "btn-primary" : "btn-secondary"}
                style={{ padding: "5px 10px", fontSize: 12 }}
                aria-label={pl.is_favorite ? `Unfavorite ${pl.name}` : `Favorite ${pl.name}`}
                onClick={() => onTogglePlaylistFavorite(pl)}
              >
                <Heart size={13} fill={pl.is_favorite ? "currentColor" : "none"} />
              </button>
            )}
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "5px 10px", fontSize: 12 }}
              onClick={() => onDuplicatePlaylist(pl.id)}
            >
              <Copy size={13} />
              {isComposerGroup ? "Save Copy" : "Duplicate"}
            </button>
            {!isComposerGroup && (
              <button
                type="button"
                className="btn-danger"
                style={{ padding: "5px 10px", fontSize: 12 }}
                aria-label={`Delete ${pl.name}`}
                onClick={() => onDeletePlaylist(pl.id)}
              >
                <Trash2 size={13} />
              </button>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}

export function PlaylistsPage({
  playlists,
  onOpenPlaylist,
  onCreatePlaylist,
  onDuplicatePlaylist,
  onDeletePlaylist,
  onTogglePlaylistFavorite,
}) {
  const customPlaylists = playlists.filter((pl) => !pl.auto_key);
  const composerPlaylists = selectComposerPlaylists(playlists, 100);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Playlists</h1>
          <p className="page-subtitle">
            {customPlaylists.length} custom · {composerPlaylists.length} composer playlists
          </p>
        </div>
        <button type="button" className="btn-primary" onClick={onCreatePlaylist}>
          <Plus size={16} />
          New Playlist
        </button>
      </div>

      <section className="section-block">
        <h2 className="section-title">Your Playlists</h2>
        {customPlaylists.length === 0 ? (
          <EmptyState
            title="No custom playlists created"
            description="Organize your tracks into custom playlists."
            action={
              <button type="button" className="btn-primary" onClick={onCreatePlaylist}>
                Create First Playlist
              </button>
            }
          />
        ) : (
          <PlaylistCardsGrid
            items={customPlaylists}
            isComposerGroup={false}
            onOpenPlaylist={onOpenPlaylist}
            onDuplicatePlaylist={onDuplicatePlaylist}
            onDeletePlaylist={onDeletePlaylist}
          />
        )}
      </section>

      {composerPlaylists.length > 0 && (
        <section className="section-block">
          <h2 className="section-title">Composers &amp; Music Directors</h2>
          <PlaylistCardsGrid
            items={composerPlaylists}
            isComposerGroup={true}
            onOpenPlaylist={onOpenPlaylist}
            onDuplicatePlaylist={onDuplicatePlaylist}
            onDeletePlaylist={onDeletePlaylist}
            onTogglePlaylistFavorite={onTogglePlaylistFavorite}
          />
        </section>
      )}
    </div>
  );
}
