import { useEffect, useState } from "react";
import {
  Heart,
  ListOrdered,
  Pause,
  Play,
  Repeat,
  Repeat1,
  Shuffle,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
} from "lucide-react";
import { usePlayer } from "../context/PlayerContext";
import { formatTime } from "../utils/format";
import { ArtworkImage } from "./ArtworkImage";
import { FullscreenPlayerModal } from "./FullscreenPlayerModal";
import { isInsideTelegramMiniApp } from "./TelegramMiniAppBridge";

const MOBILE_MEDIA_QUERY = "(max-width: 720px)";

export function PlayerBar({
  onToggleFavorite,
  expanded = false,
  onExpandedChange = null,
}) {
  const {
    currentSong,
    isPlaying,
    isBuffering,
    currentTime,
    duration,
    volume,
    muted,
    shuffle,
    repeatMode,
    queueOpen,
    setQueueOpen,
    togglePlayPause,
    playNextTrack,
    playPrevTrack,
    seekTo,
    setVolumeLevel,
    toggleMute,
    toggleShuffle,
    cycleRepeat,
  } = usePlayer();
  const [mobileVolumeOpen, setMobileVolumeOpen] = useState(false);
  const [localExpanded, setLocalExpanded] = useState(false);
  const [isMobileViewport, setIsMobileViewport] = useState(() =>
    typeof window !== "undefined" && window.matchMedia
      ? window.matchMedia(MOBILE_MEDIA_QUERY).matches
      : false
  );

  const isExpanded = onExpandedChange ? expanded : localExpanded;
  const setExpanded = onExpandedChange || setLocalExpanded;
  const isMiniApp =
    typeof window !== "undefined" && isInsideTelegramMiniApp(window.Telegram?.WebApp);
  const canExpand = Boolean(currentSong) && (isMobileViewport || isMiniApp);

  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia(MOBILE_MEDIA_QUERY);
    const onChange = (e) => setIsMobileViewport(e.matches);
    setIsMobileViewport(mq.matches);
    mq.addEventListener?.("change", onChange);
    return () => mq.removeEventListener?.("change", onChange);
  }, []);

  useEffect(() => {
    if (isExpanded && !canExpand) {
      setExpanded(false);
    }
  }, [isExpanded, canExpand, setExpanded]);

  const handleOpenFullscreen = () => {
    if (!canExpand) return;
    setMobileVolumeOpen(false);
    setQueueOpen(false);
    setExpanded(true);
  };

  const totalDur = duration || currentSong?.duration || 0;
  const effectiveVolume = muted ? 0 : volume;
  const currentPos = Math.min(currentTime, totalDur || 0);
  const progressPct =
    totalDur > 0 ? Math.min(100, Math.max(0, (currentPos / totalDur) * 100)) : 0;

  const trackContent = (
    <>
      <div className="player-art">
        <ArtworkImage song={currentSong} size={52} />
      </div>
      <div style={{ minWidth: 0, flex: 1 }}>
        <div className="song-title-text" data-testid="player-title">
          {currentSong ? currentSong.title : "Nothing playing"}
        </div>
        <div className="song-artist-text" data-testid="player-artist">
          {currentSong ? currentSong.artist : "Select a song to start"}
        </div>
      </div>
    </>
  );

  return (
    <>
      <footer className="player-bar" aria-label="Audio player">
        <div className="player-track-info">
          {canExpand ? (
            <button
              type="button"
              className="player-track-trigger expandable"
              aria-label={`Open full player for ${currentSong.title}`}
              onClick={handleOpenFullscreen}
            >
              {trackContent}
            </button>
          ) : (
            <div className="player-track-trigger">{trackContent}</div>
          )}
          {currentSong && (
            <button
              type="button"
              className={`icon-btn ${currentSong.is_favorite ? "active" : ""}`}
              aria-label={currentSong.is_favorite ? "Remove from favorites" : "Add to favorites"}
              onClick={(e) => {
                e.stopPropagation();
                onToggleFavorite(currentSong);
              }}
            >
              <Heart
                size={17}
                fill={currentSong.is_favorite ? "currentColor" : "none"}
              />
            </button>
          )}
        </div>

      <div className="player-controls-col">
        <div className="player-buttons">
          <button
            type="button"
            className={`icon-btn ${shuffle ? "active" : ""}`}
            aria-label="Toggle shuffle"
            aria-pressed={shuffle}
            title="Shuffle"
            onClick={toggleShuffle}
          >
            <Shuffle size={17} />
          </button>
          <button
            type="button"
            className="icon-btn"
            aria-label="Previous track"
            title="Previous"
            disabled={!currentSong}
            onClick={playPrevTrack}
          >
            <SkipBack size={18} />
          </button>
          <button
            type="button"
            className="play-pause-btn"
            aria-label={isPlaying ? "Pause" : "Play"}
            disabled={!currentSong}
            onClick={togglePlayPause}
          >
            {isPlaying ? (
              <Pause size={18} fill="currentColor" />
            ) : (
              <Play size={18} fill="currentColor" style={{ marginLeft: 2 }} />
            )}
          </button>
          <button
            type="button"
            className="icon-btn"
            aria-label="Next track"
            title="Next"
            disabled={!currentSong}
            onClick={playNextTrack}
          >
            <SkipForward size={18} />
          </button>
          <button
            type="button"
            className={`icon-btn ${repeatMode !== "off" ? "active" : ""}`}
            aria-label={`Repeat mode: ${repeatMode}`}
            title={`Repeat: ${repeatMode}`}
            onClick={cycleRepeat}
          >
            {repeatMode === "one" ? <Repeat1 size={17} /> : <Repeat size={17} />}
          </button>
        </div>

        <div className="progress-row">
          <span className="time-label" data-testid="player-current-time">
            {formatTime(currentTime)}
          </span>
          <input
            type="range"
            className="range-slider timeline-slider"
            aria-label="Seek playback position"
            min={0}
            max={totalDur > 0 ? totalDur : 100}
            step={0.5}
            value={currentPos}
            disabled={!currentSong}
            style={{
              background: `linear-gradient(to right, #ffffff ${progressPct}%, rgba(255, 255, 255, 0.22) ${progressPct}%)`,
            }}
            onChange={(e) => seekTo(Number(e.target.value))}
          />
          <span className="time-label right" data-testid="player-duration">
            {isBuffering ? "..." : formatTime(totalDur)}
          </span>
        </div>
      </div>

      <div className="player-right-col">
        <button
          type="button"
          className={`icon-btn ${queueOpen ? "active" : ""}`}
          aria-label="Toggle playback queue"
          aria-expanded={queueOpen}
          title="Queue"
          onClick={() => {
            setMobileVolumeOpen(false);
            setQueueOpen(!queueOpen);
          }}
        >
          <ListOrdered size={18} />
        </button>

        <div className="volume-control-wrap">
          <button
            type="button"
            className="icon-btn desktop-mute-btn"
            aria-label={effectiveVolume === 0 ? "Unmute" : "Mute"}
            title={effectiveVolume === 0 ? "Unmute" : "Mute"}
            onClick={toggleMute}
          >
            {effectiveVolume === 0 ? <VolumeX size={18} /> : <Volume2 size={18} />}
          </button>

          <button
            type="button"
            className={`icon-btn mobile-volume-btn ${mobileVolumeOpen ? "active" : ""}`}
            aria-label="Volume controls"
            aria-expanded={mobileVolumeOpen}
            title="Volume"
            onClick={() => setMobileVolumeOpen((open) => !open)}
          >
            {effectiveVolume === 0 ? <VolumeX size={18} /> : <Volume2 size={18} />}
          </button>

          <input
            type="range"
            className="range-slider volume-slider"
            aria-label="Volume"
            min={0}
            max={1}
            step={0.02}
            value={effectiveVolume}
            onChange={(e) => setVolumeLevel(Number(e.target.value))}
          />

          {mobileVolumeOpen && (
            <div className="volume-popover" role="dialog" aria-label="Mobile volume">
              <button
                type="button"
                className="icon-btn"
                aria-label={effectiveVolume === 0 ? "Unmute" : "Mute"}
                onClick={toggleMute}
              >
                {effectiveVolume === 0 ? <VolumeX size={17} /> : <Volume2 size={17} />}
              </button>
              <input
                type="range"
                className="range-slider"
                aria-label="Mobile volume slider"
                min={0}
                max={1}
                step={0.02}
                value={effectiveVolume}
                onChange={(e) => setVolumeLevel(Number(e.target.value))}
              />
              <span className="time-label right" style={{ minWidth: 34 }}>
                {Math.round(effectiveVolume * 100)}%
              </span>
            </div>
          )}
        </div>
      </div>
      </footer>

      {isExpanded && canExpand && (
        <FullscreenPlayerModal
          onClose={() => setExpanded(false)}
          onToggleFavorite={onToggleFavorite}
        />
      )}
    </>
  );
}
