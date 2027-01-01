import { useEffect } from "react";
import {
  ChevronDown,
  Heart,
  Pause,
  Play,
  Repeat,
  Repeat1,
  Shuffle,
  SkipBack,
  SkipForward,
} from "lucide-react";
import { usePlayer } from "../context/PlayerContext";
import { formatTime } from "../utils/format";
import { ArtworkImage } from "./ArtworkImage";

export function FullscreenPlayerModal({ onClose, onToggleFavorite }) {
  const {
    currentSong,
    isPlaying,
    isBuffering,
    currentTime,
    duration,
    shuffle,
    repeatMode,
    playerError,
    clearError,
    togglePlayPause,
    playNextTrack,
    playPrevTrack,
    seekTo,
    toggleShuffle,
    cycleRepeat,
  } = usePlayer();

  useEffect(() => {
    const onKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose]);

  if (!currentSong) return null;

  const totalDur = duration || currentSong.duration || 0;
  const currentPos = Math.min(currentTime, totalDur || 0);
  const progressPct =
    totalDur > 0 ? Math.min(100, Math.max(0, (currentPos / totalDur) * 100)) : 0;

  return (
    <div
      className="fullscreen-player"
      role="dialog"
      aria-modal="true"
      aria-label="Full screen player"
      data-testid="fullscreen-player"
    >
      <div className="fullscreen-player-header">
        <button
          type="button"
          className="fullscreen-icon-btn"
          aria-label="Minimize player"
          onClick={onClose}
        >
          <ChevronDown size={28} />
        </button>
        <span className="fullscreen-player-label">Now Playing</span>
        <span className="fullscreen-header-spacer" aria-hidden="true" />
      </div>

      <div className="fullscreen-player-body">
        <div className="fullscreen-player-art">
          <ArtworkImage song={currentSong} size={360} />
        </div>

        <div className="fullscreen-player-footer">
          {playerError && (
            <div className="error-banner" role="alert" style={{ marginBottom: 0 }}>
              <span>{playerError}</span>
              <button type="button" className="btn-secondary" onClick={clearError}>
                Dismiss
              </button>
            </div>
          )}
          <div className="fullscreen-track-row">
            <div className="fullscreen-track-meta">
              <div className="fullscreen-track-title">{currentSong.title}</div>
              <div className="fullscreen-track-artist">{currentSong.artist}</div>
            </div>
            <button
              type="button"
              className={`fullscreen-icon-btn ${currentSong.is_favorite ? "active" : ""}`}
              aria-label={
                currentSong.is_favorite ? "Remove from favorites" : "Add to favorites"
              }
              onClick={() => onToggleFavorite(currentSong)}
            >
              <Heart
                size={24}
                fill={currentSong.is_favorite ? "currentColor" : "none"}
              />
            </button>
          </div>

          <div className="fullscreen-progress">
            <input
              type="range"
              className="range-slider timeline-slider fullscreen-slider"
              aria-label="Seek playback position"
              min={0}
              max={totalDur > 0 ? totalDur : 100}
              step={0.5}
              value={currentPos}
              style={{
                background: `linear-gradient(to right, #ffffff ${progressPct}%, rgba(255, 255, 255, 0.24) ${progressPct}%)`,
              }}
              onChange={(e) => seekTo(Number(e.target.value))}
            />
            <div className="fullscreen-time-row">
              <span>{formatTime(currentTime)}</span>
              <span>{isBuffering ? "..." : formatTime(totalDur)}</span>
            </div>
          </div>

          <div className="fullscreen-controls">
            <button
              type="button"
              className={`fullscreen-icon-btn ${shuffle ? "active" : ""}`}
              aria-label="Toggle shuffle"
              aria-pressed={shuffle}
              onClick={toggleShuffle}
            >
              <Shuffle size={22} />
            </button>

            <button
              type="button"
              className="fullscreen-icon-btn fullscreen-skip-btn"
              aria-label="Previous track"
              onClick={playPrevTrack}
            >
              <SkipBack size={30} fill="currentColor" />
            </button>

            <button
              type="button"
              className="fullscreen-play-pause-btn"
              aria-label={isPlaying ? "Pause" : "Play"}
              onClick={togglePlayPause}
            >
              {isPlaying ? (
                <Pause size={30} fill="currentColor" />
              ) : (
                <Play size={30} fill="currentColor" style={{ marginLeft: 3 }} />
              )}
            </button>

            <button
              type="button"
              className="fullscreen-icon-btn fullscreen-skip-btn"
              aria-label="Next track"
              onClick={playNextTrack}
            >
              <SkipForward size={30} fill="currentColor" />
            </button>

            <button
              type="button"
              className={`fullscreen-icon-btn ${repeatMode !== "off" ? "active" : ""}`}
              aria-label={`Repeat mode: ${repeatMode}`}
              onClick={cycleRepeat}
            >
              {repeatMode === "one" ? <Repeat1 size={22} /> : <Repeat size={22} />}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
