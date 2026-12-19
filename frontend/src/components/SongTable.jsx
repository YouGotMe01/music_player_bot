import {
  ArrowDown,
  ArrowUp,
  Heart,
  ListEnd,
  ListPlus,
  Pause,
  Play,
  Plus,
  Trash2,
} from "lucide-react";
import { usePlayer } from "../context/PlayerContext";
import { formatTime } from "../utils/format";
import { ArtworkImage } from "./ArtworkImage";

export function SongTable({
  songs,
  onToggleFavorite,
  onAddToPlaylistClick,
  onRemoveFromPlaylist = null,
  onMoveSong = null,
  onTrackPlay = null,
  playbackContext = null,
  alwaysShowThumb = false,
}) {
  const { currentSong, isPlaying, playSong, togglePlayPause, addToQueue, playNextInQueue } =
    usePlayer();

  const handlePlay = (song) => {
    playSong(song, songs, playbackContext);
    onTrackPlay?.(song);
  };

  if (!songs || songs.length === 0) return null;

  return (
    <div
      className={`song-list ${alwaysShowThumb ? "song-list-show-thumb" : ""}`}
      role="table"
      aria-label="Songs"
    >
      <div className="song-row song-row-header" role="row">
        <span className="song-index-col">#</span>
        <span>Title</span>
        <span className="song-album-col">Album</span>
        <span className="song-duration" style={{ textAlign: "right" }}>Time</span>
        <span style={{ textAlign: "right" }}>Actions</span>
      </div>

      {songs.map((song, idx) => {
        const isCurrent = currentSong?.id === song.id;
        return (
          <div
            key={song.id}
            className={`song-row ${isCurrent ? "playing" : ""}`}
            role="row"
            data-testid={`song-row-${song.id}`}
          >
            <div className="song-index">
              <button
                type="button"
                className="icon-btn"
                aria-label={isCurrent && isPlaying ? `Pause ${song.title}` : `Play ${song.title}`}
                onClick={() => (isCurrent ? togglePlayPause() : handlePlay(song))}
              >
                {isCurrent && isPlaying ? (
                  <Pause size={15} fill="currentColor" />
                ) : (
                  <Play size={15} fill="currentColor" />
                )}
              </button>
            </div>

            <button
              type="button"
              className="song-main song-main-btn"
              onClick={() => handlePlay(song)}
            >
              <div className="song-thumb">
                <ArtworkImage song={song} size={40} />
              </div>
              <div className="song-title-wrap">
                <span className="song-title-text">{song.title}</span>
                <span className="song-artist-text">{song.artist}</span>
              </div>
            </button>

            <span className="song-album-text song-album-col">{song.album}</span>
            <span className="song-duration">{formatTime(song.duration)}</span>

            <div className="song-actions">
              <button
                type="button"
                className={`icon-btn ${song.is_favorite ? "active" : ""}`}
                aria-label={song.is_favorite ? `Unlike ${song.title}` : `Like ${song.title}`}
                title="Favorite"
                onClick={() => onToggleFavorite(song)}
              >
                <Heart size={15} fill={song.is_favorite ? "currentColor" : "none"} />
              </button>

              <button
                type="button"
                className="icon-btn"
                aria-label={`Play ${song.title} next`}
                title="Play next"
                onClick={() => playNextInQueue(song)}
              >
                <ListEnd size={15} />
              </button>

              <button
                type="button"
                className="icon-btn"
                aria-label={`Add ${song.title} to queue`}
                title="Add to queue"
                onClick={() => addToQueue(song)}
              >
                <ListPlus size={15} />
              </button>

              {onAddToPlaylistClick && (
                <button
                  type="button"
                  className="icon-btn"
                  aria-label={`Add ${song.title} to playlist`}
                  title="Add to playlist"
                  onClick={() => onAddToPlaylistClick(song)}
                >
                  <Plus size={15} />
                </button>
              )}

              {onMoveSong && (
                <>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Move ${song.title} up`}
                    disabled={idx === 0}
                    onClick={() => onMoveSong(idx, idx - 1)}
                  >
                    <ArrowUp size={14} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Move ${song.title} down`}
                    disabled={idx === songs.length - 1}
                    onClick={() => onMoveSong(idx, idx + 1)}
                  >
                    <ArrowDown size={14} />
                  </button>
                </>
              )}

              {onRemoveFromPlaylist && (
                <button
                  type="button"
                  className="icon-btn"
                  aria-label={`Remove ${song.title} from playlist`}
                  title="Remove from playlist"
                  onClick={() => onRemoveFromPlaylist(song.id)}
                >
                  <Trash2 size={14} />
                </button>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
