import { Infinity as InfinityIcon, Trash2, X } from "lucide-react";
import { usePlayer } from "../context/PlayerContext";

export function QueueDrawer() {
  const {
    queue,
    currentIndex,
    playbackContext,
    queueOpen,
    setQueueOpen,
    autoplayRandom,
    toggleAutoplayRandom,
    jumpToQueueIndex,
    removeFromQueue,
    clearQueue,
  } = usePlayer();

  if (!queueOpen) return null;

  return (
    <aside className="queue-drawer" aria-label="Playback queue">
      <div className="queue-header">
        <div style={{ minWidth: 0 }}>
          <strong style={{ fontSize: 14, display: "block" }}>Play Queue ({queue.length})</strong>
          {playbackContext?.name && queue.length > 0 && (
            <span
              style={{
                fontSize: 11,
                color: "var(--text-secondary)",
                display: "block",
                overflow: "hidden",
                textOverflow: "ellipsis",
                whiteSpace: "nowrap",
              }}
            >
              From {playbackContext.name}
            </span>
          )}
        </div>
        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <button
            type="button"
            className="btn-secondary"
            aria-pressed={autoplayRandom}
            title="Play random library songs when queue ends"
            style={{
              padding: "4px 10px",
              fontSize: 12,
              borderColor: autoplayRandom ? "var(--accent)" : undefined,
              color: autoplayRandom ? "var(--accent)" : undefined,
            }}
            onClick={toggleAutoplayRandom}
          >
            <InfinityIcon size={13} />
            Autoplay
          </button>
          {queue.length > 0 && (
            <button
              type="button"
              className="btn-secondary"
              style={{ padding: "4px 10px", fontSize: 12 }}
              onClick={clearQueue}
            >
              <Trash2 size={13} />
              Clear
            </button>
          )}
          <button
            type="button"
            className="icon-btn"
            aria-label="Close queue"
            onClick={() => setQueueOpen(false)}
          >
            <X size={16} />
          </button>
        </div>
      </div>

      <div className="queue-list">
        {queue.length === 0 ? (
          <div style={{ padding: 20, textAlign: "center", color: "var(--text-secondary)", fontSize: 13 }}>
            Queue is empty. Click a song or choose Add to Queue.
          </div>
        ) : (
          queue.map((song, idx) => (
            <div
              key={`${song.id}-${idx}`}
              className={`queue-item ${idx === currentIndex ? "current" : ""}`}
            >
              <button
                type="button"
                onClick={() => jumpToQueueIndex(idx)}
                style={{ textAlign: "left", minWidth: 0, flex: 1 }}
              >
                <div className="song-title-text" style={{ fontSize: 13 }}>
                  {song.title}
                </div>
                <div className="song-artist-text">{song.artist}</div>
              </button>
              <button
                type="button"
                className="icon-btn"
                aria-label={`Remove ${song.title} from queue`}
                onClick={() => removeFromQueue(idx)}
              >
                <X size={14} />
              </button>
            </div>
          ))
        )}
      </div>
    </aside>
  );
}
