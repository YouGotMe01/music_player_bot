import { useEffect, useState } from "react";
import { ListMusic, Music2 } from "lucide-react";

export function ArtworkImage({ song, size = 40, className = "" }) {
  const [failed, setFailed] = useState(false);

  if (!song || !song.has_artwork || failed) {
    return (
      <div className={`artwork-box ${className}`} aria-hidden="true">
        <Music2 size={Math.max(16, Math.round(size * 0.45))} />
      </div>
    );
  }

  return (
    <div className={`artwork-box ${className}`}>
      <img
        src={`/api/songs/${song.id}/artwork`}
        alt={`${song.title} artwork`}
        loading="lazy"
        onError={() => setFailed(true)}
      />
    </div>
  );
}

export function PlaylistArtwork({
  playlist,
  size = 48,
  fallbackIcon: FallbackIcon = ListMusic,
  className = "",
}) {
  const [coverFailed, setCoverFailed] = useState(false);

  useEffect(() => {
    setCoverFailed(false);
  }, [playlist?.id, playlist?.has_cover_image]);

  if (playlist?.has_cover_image && !coverFailed) {
    return (
      <div className={`artwork-box ${className}`} style={{ width: "100%", height: "100%" }}>
        <img
          src={`/api/playlists/${playlist.id}/cover`}
          alt={`${playlist.name} cover`}
          loading="lazy"
          onError={() => setCoverFailed(true)}
        />
      </div>
    );
  }

  if (playlist?.cover_song_id) {
    return (
      <ArtworkImage
        song={{ id: playlist.cover_song_id, title: playlist.name, has_artwork: true }}
        size={size}
        className={className}
      />
    );
  }

  return (
    <div className={`artwork-box ${className}`} aria-hidden="true">
      <FallbackIcon size={Math.max(18, Math.round(size * 0.35))} color="var(--text-secondary)" />
    </div>
  );
}
