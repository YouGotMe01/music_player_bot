import { useState } from "react";
import { Music2 } from "lucide-react";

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
