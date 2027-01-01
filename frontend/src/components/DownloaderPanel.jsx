import { useCallback, useEffect, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Disc3,
  Download,
  ExternalLink,
  Loader2,
  Music,
  RefreshCw,
  Search,
  Square,
  X,
} from "lucide-react";
import { api } from "../api/client";
import {
  detectMusicUrlKind,
  formatDownloadSourceLabel,
  formatQualityLabel,
} from "../utils/downloaderLogic";
import { formatBytes, formatTime } from "../utils/format";
import { EmptyState } from "./EmptyState";
import { RemoteAlbumModal } from "./RemoteAlbumModal";

function RemoteResultCard({ item, busy, onInspectAlbum, onDownloadSong }) {
  const [imgErr, setImgErr] = useState(false);

  return (
    <div className="downloader-result-card">
      <div className="downloader-result-main">
        <div className="downloader-result-art">
          {item.thumbnail_url && !imgErr ? (
            <img src={item.thumbnail_url} alt={item.title} onError={() => setImgErr(true)} />
          ) : (
            <div className="artwork-box" aria-hidden="true">
              {item.kind === "album" ? <Disc3 size={22} /> : <Music size={20} />}
            </div>
          )}
        </div>

        <div className="downloader-result-meta">
          <div className="downloader-result-badges">
            <span className="downloader-source-pill">
              {formatDownloadSourceLabel(item.source)}
            </span>
            <span className="downloader-kind-pill">
              {item.kind === "album" ? "Album" : "Song"}
            </span>
          </div>
          <div className="downloader-result-title">{item.title}</div>
          {item.subtitle && <div className="downloader-result-sub">{item.subtitle}</div>}
        </div>
      </div>

      <div className="downloader-result-actions">
        {item.kind === "album" ? (
          <button
            type="button"
            className="btn-primary downloader-action-btn"
            disabled={busy}
            onClick={() => onInspectAlbum(item.source, item.target)}
          >
            <Disc3 size={14} />
            <span>Tracks &amp; Quality</span>
          </button>
        ) : (
          <div className="downloader-song-quality-row">
            <button
              type="button"
              className="btn-primary downloader-q-btn"
              disabled={busy}
              onClick={() => onDownloadSong(item, "320")}
            >
              <Download size={13} />
              <span>320 MP3</span>
            </button>
            <button
              type="button"
              className="btn-secondary downloader-q-btn"
              disabled={busy}
              onClick={() => onDownloadSong(item, "flac")}
            >
              <span>FLAC</span>
            </button>
            <button
              type="button"
              className="btn-secondary downloader-q-btn"
              disabled={busy}
              onClick={() => onDownloadSong(item, "128")}
            >
              <span>128</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function DownloadTaskCard({ task, cancellingGid, onCancel, onSwitchToLibrary }) {
  const isActive = task.status === "queued" || task.status === "running";
  const pct = Math.max(0, Math.min(100, Number(task.progress_pct || 0)));

  const statusClass =
    task.status === "completed"
      ? "badge-ok"
      : task.status === "failed"
      ? "badge-warn"
      : task.status === "cancelled"
      ? "badge-muted"
      : "badge-live";

  const bytesMeta =
    task.total_bytes > 0
      ? `${formatBytes(task.downloaded_bytes)} / ${formatBytes(task.total_bytes)}${
          task.speed_bps > 0 ? ` • ${formatBytes(task.speed_bps)}/s` : ""
        }${task.eta_seconds != null ? ` • ETA ${formatTime(task.eta_seconds)}` : ""}`
      : "";

  return (
    <div className="download-task-card" data-testid={`download-task-${task.gid}`}>
      <div className="download-task-top">
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="download-task-title-row">
            <span className="downloader-source-pill">{formatDownloadSourceLabel(task.source)}</span>
            <span className="download-task-gid">#{task.gid}</span>
            <span className={`badge ${statusClass}`}>{task.stage || task.status}</span>
          </div>
          <div className="download-task-title">{task.title || task.query_or_url}</div>
        </div>

        {isActive ? (
          <button
            type="button"
            className="btn-danger downloader-q-btn"
            aria-label={`Cancel task ${task.gid}`}
            disabled={cancellingGid === task.gid}
            onClick={() => onCancel(task.gid)}
          >
            <Square size={12} />
            <span>{cancellingGid === task.gid ? "Cancelling..." : "Cancel"}</span>
          </button>
        ) : (
          task.status === "completed" &&
          task.uploaded_tracks > 0 &&
          onSwitchToLibrary && (
            <button
              type="button"
              className="btn-secondary downloader-q-btn"
              onClick={() => onSwitchToLibrary(task.title)}
            >
              <CheckCircle2 size={13} className="accent-text" />
              <span>In Library</span>
            </button>
          )
        )}
      </div>

      {isActive && (
        <>
          <div className="progress-track" aria-hidden="true">
            <div className="progress-fill" style={{ width: `${pct}%` }} />
          </div>
          <div className="download-task-sub">
            <span>
              {task.total_tracks > 0
                ? `Track ${task.current_track_idx}/${task.total_tracks}`
                : "Preparing"}
              {task.current_track_name ? ` • ${task.current_track_name}` : ""}
            </span>
            <span>{bytesMeta || `${pct.toFixed(0)}%`}</span>
          </div>
        </>
      )}

      {!isActive && (
        <div className="download-task-sub">
          <span>
            Uploaded: {task.uploaded_tracks} • Skipped: {task.skipped_duplicates} • Failed:{" "}
            {task.failed_tracks}
          </span>
          <span>{formatQualityLabel(task.quality)}</span>
        </div>
      )}

      {task.error_message && (
        <div className="download-task-error">
          <AlertCircle size={13} style={{ flexShrink: 0, marginTop: 2 }} />
          <span>{task.error_message}</span>
        </div>
      )}
    </div>
  );
}

/** In-app equivalent of Telegram Bot /search, /dl, /album inspect, and live /status queue. */
export function DownloaderPanel({
  initialQuery = "",
  autoSearchToken = 0,
  tasks = [],
  onTasksChanged,
  onSwitchToLibrary,
}) {
  const [query, setQuery] = useState(initialQuery);
  const [sourceMode, setSourceMode] = useState("auto"); // "auto" | "web" | "spotify"
  const [directQuality, setDirectQuality] = useState("320");
  const [forceReupload, setForceReupload] = useState(false);

  const [searching, setSearching] = useState(false);
  const [searchResult, setSearchResult] = useState(null);
  const [albumLoading, setAlbumLoading] = useState(false);
  const [activeAlbum, setActiveAlbum] = useState(null);
  const [queueBusy, setQueueBusy] = useState(false);
  const [cancellingGid, setCancellingGid] = useState("");
  const [error, setError] = useState("");
  const [statusNotice, setStatusNotice] = useState("");

  const detectedKind = detectMusicUrlKind(query);

  const inspectAlbum = useCallback(async (source, target) => {
    setAlbumLoading(true);
    setError("");
    try {
      const detail = await api.getRemoteAlbumDetail(source, target);
      setActiveAlbum(detail);
    } catch (err) {
      setError(err.message || "Failed to load album tracks");
    } finally {
      setAlbumLoading(false);
    }
  }, []);

  const runSearch = useCallback(
    async (rawText, modeOverride = sourceMode) => {
      const q = (rawText || "").trim();
      if (!q) return;

      const urlKind = detectMusicUrlKind(q);
      if (modeOverride === "spotify" || urlKind === "spotify" || urlKind === "web") {
        // Direct link or Spotify query is queued via the quick-download card or directly on explicit submit
        setSearchResult({
          query: q,
          source_used: "url",
          detected_url_source: urlKind || "spotify",
          items: [],
        });
        setError("");
        return;
      }

      if (urlKind === "masstamilan") {
        setSearchResult({
          query: q,
          source_used: "url",
          detected_url_source: "masstamilan",
          items: [],
        });
        await inspectAlbum("masstamilan", q);
        return;
      }

      setSearching(true);
      setError("");
      setStatusNotice("");
      try {
        const res = await api.searchOnlineMusic(q, {
          source: modeOverride === "web" ? "web" : "auto",
          limit: 8,
        });
        setSearchResult(res);
        if (res?.detected_url_source === "masstamilan") {
          await inspectAlbum("masstamilan", q);
        }
      } catch (err) {
        setError(err.message || "Online search failed");
      } finally {
        setSearching(false);
      }
    },
    [inspectAlbum, sourceMode]
  );

  // Sync external "Search online for <query>" triggers from Library Search
  useEffect(() => {
    if (autoSearchToken > 0 && initialQuery.trim()) {
      setQuery(initialQuery);
      runSearch(initialQuery, "auto");
    }
  }, [autoSearchToken, initialQuery, runSearch]);

  const queueTask = async (payload) => {
    setQueueBusy(true);
    setError("");
    setStatusNotice("");
    try {
      const created = await api.createDownloadTask(payload);
      setStatusNotice(`Queued "${created.title}" (#${created.gid}) for Telegram upload.`);
      setActiveAlbum(null);
      await onTasksChanged?.();
    } catch (err) {
      setError(err.message || "Failed to queue download");
    } finally {
      setQueueBusy(false);
    }
  };

  const isDirectAction =
    sourceMode === "spotify" || detectedKind === "spotify" || detectedKind === "web";

  const handleSubmit = (e) => {
    e.preventDefault();
    if (isDirectAction) {
      handleDirectDownload();
      return;
    }
    runSearch(query, sourceMode);
  };

  const handleDirectDownload = () => {
    const clean = query.trim();
    if (!clean) return;
    if (detectedKind === "masstamilan") {
      inspectAlbum("masstamilan", clean);
      return;
    }
    const targetSource =
      detectedKind === "web"
        ? "web"
        : detectedKind === "spotify" || sourceMode === "spotify"
        ? "spotify"
        : "auto";
    queueTask({
      source: targetSource,
      query_or_url: clean,
      quality: directQuality,
      force: forceReupload,
    });
  };

  const handleCancelTask = async (gid) => {
    setCancellingGid(gid);
    setError("");
    try {
      await api.cancelDownloadTask(gid);
      await onTasksChanged?.();
    } catch (err) {
      setError(err.message || "Failed to cancel task");
    } finally {
      setCancellingGid("");
    }
  };

  const activeTasks = tasks.filter((t) => t.status === "queued" || t.status === "running");
  const finishedTasks = tasks.filter((t) => t.status !== "queued" && t.status !== "running");

  const showDirectCard =
    Boolean(detectedKind) ||
    sourceMode === "spotify" ||
    searchResult?.source_used === "url";

  const directSourceLabel =
    detectedKind === "masstamilan"
      ? "Masstamilan Album Link"
      : detectedKind === "web"
      ? "YouTube Music Link"
      : "Spotify / Direct Download";

  return (
    <div className="downloader-panel" data-testid="online-downloader-panel">
      <form className="downloader-search-form" onSubmit={handleSubmit}>
        <div className="search-input-row" style={{ flex: 1, minWidth: 0 }}>
          <Search size={17} className="search-icon" />
          <input
            type="search"
            className="search-input"
            aria-label="Search online music or paste link"
            placeholder="Movie / song name or Spotify, YouTube, Masstamilan URL..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query && (
            <button
              type="button"
              className="search-clear-btn"
              aria-label="Clear online search"
              onClick={() => {
                setQuery("");
                setSearchResult(null);
                setError("");
              }}
            >
              <X size={16} />
            </button>
          )}
        </div>
        <button
          type="submit"
          className="btn-primary downloader-submit-btn"
          disabled={searching || queueBusy || albumLoading || !query.trim()}
        >
          {searching || queueBusy ? (
            <Loader2 size={15} className="spin" />
          ) : isDirectAction ? (
            <Download size={15} />
          ) : (
            <Search size={15} />
          )}
          <span>
            {searching
              ? "Searching..."
              : queueBusy
              ? "Queueing..."
              : isDirectAction
              ? "Download"
              : "Search Online"}
          </span>
        </button>
      </form>

      <div className="downloader-controls-row">
        <div className="downloader-source-pills" role="group" aria-label="Search source">
          {[
            { id: "auto", label: "Auto (/search)" },
            { id: "web", label: "YouTube Music" },
            { id: "spotify", label: "Spotify" },
          ].map((opt) => (
            <button
              key={opt.id}
              type="button"
              className={`downloader-pill ${sourceMode === opt.id ? "active" : ""}`}
              aria-pressed={sourceMode === opt.id}
              onClick={() => {
                setSourceMode(opt.id);
                if (query.trim() && opt.id !== "spotify" && !detectMusicUrlKind(query)) {
                  runSearch(query, opt.id);
                }
              }}
            >
              {opt.label}
            </button>
          ))}
        </div>

        <label className="downloader-force-check">
          <input
            type="checkbox"
            checked={forceReupload}
            onChange={(e) => setForceReupload(e.target.checked)}
          />
          <span>Force re-upload</span>
        </label>
      </div>

      {error && (
        <div className="error-banner" role="alert">
          <span>{error}</span>
          <button type="button" className="btn-secondary" onClick={() => setError("")}>
            Dismiss
          </button>
        </div>
      )}

      {statusNotice && (
        <div className="downloader-notice-banner" role="status">
          <CheckCircle2 size={16} className="accent-text" style={{ flexShrink: 0 }} />
          <span>{statusNotice}</span>
        </div>
      )}

      {showDirectCard && query.trim() && (
        <div className="downloader-direct-card">
          <div style={{ minWidth: 0, flex: 1 }}>
            <div className="downloader-source-pill">{directSourceLabel}</div>
            <div style={{ fontSize: 13.5, fontWeight: 600, marginTop: 6, wordBreak: "break-word" }}>
              {query.trim()}
            </div>
            <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>
              Downloads audio with original tags &amp; artwork directly to your Telegram library.
            </div>
          </div>

          <div className="downloader-direct-actions">
            {detectedKind !== "masstamilan" && (
              <select
                className="select-input"
                aria-label="Download quality"
                value={directQuality}
                onChange={(e) => setDirectQuality(e.target.value)}
              >
                <option value="320">320kbps MP3 (Recommended)</option>
                <option value="auto">Auto (Server Default)</option>
                <option value="flac">FLAC (Lossless)</option>
                <option value="128">128kbps MP3</option>
              </select>
            )}
            <button
              type="button"
              className="btn-primary"
              disabled={queueBusy || albumLoading}
              onClick={handleDirectDownload}
            >
              {detectedKind === "masstamilan" ? (
                <>
                  <ExternalLink size={15} />
                  <span>{albumLoading ? "Loading..." : "Inspect Album"}</span>
                </>
              ) : (
                <>
                  <Download size={15} />
                  <span>{queueBusy ? "Queueing..." : "Download to Telegram"}</span>
                </>
              )}
            </button>
          </div>
        </div>
      )}

      {albumLoading && (
        <div className="downloader-notice-banner">
          <Loader2 size={15} className="spin accent-text" />
          <span>Fetching album tracks and quality options...</span>
        </div>
      )}

      {searchResult && searchResult.source_used !== "url" && (
        <section className="section-block" data-testid="online-search-results">
          <div className="section-header-row">
            <h2 className="section-title">
              {formatDownloadSourceLabel(searchResult.source_used)} Results
            </h2>
            <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
              {searchResult.items.length} matches
            </span>
          </div>

          {searchResult.fallback_reason && (
            <div className="downloader-fallback-note">{searchResult.fallback_reason}</div>
          )}

          {searchResult.items.length === 0 ? (
            <EmptyState
              title={`No online matches for "${searchResult.query}"`}
              description="Try another movie/song spelling or paste a Spotify / YouTube Music link directly."
            />
          ) : (
            <div className="downloader-results-list">
              {searchResult.items.map((item) => (
                <RemoteResultCard
                  key={`${item.source}:${item.target}`}
                  item={item}
                  busy={queueBusy || albumLoading}
                  onInspectAlbum={inspectAlbum}
                  onDownloadSong={(songItem, q) =>
                    queueTask({
                      source: songItem.source,
                      query_or_url: songItem.target,
                      title: songItem.title,
                      quality: q,
                      force: forceReupload,
                    })
                  }
                />
              ))}
            </div>
          )}
        </section>
      )}

      {!searchResult && !showDirectCard && activeTasks.length === 0 && (
        <EmptyState
          title="Search & download straight to Telegram"
          description="Mirrors your Telegram Bot /search: checks Masstamilan (with automatic YouTube Music fallback), supports Spotify & YouTube links, and adds songs directly to Isaimini."
        />
      )}

      <section className="section-block" data-testid="download-queue-section">
        <div className="section-header-row">
          <h2 className="section-title">
            Download Queue {activeTasks.length > 0 ? `(${activeTasks.length} active)` : ""}
          </h2>
          <button
            type="button"
            className="section-link-btn"
            style={{ display: "inline-flex", alignItems: "center", gap: 5 }}
            onClick={() => onTasksChanged?.()}
          >
            <RefreshCw size={13} />
            <span>Refresh</span>
          </button>
        </div>

        {tasks.length === 0 ? (
          <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>
            No downloads yet. Pick any album or song above to send it directly to your Telegram channel.
          </div>
        ) : (
          <div className="download-tasks-list">
            {activeTasks.map((t) => (
              <DownloadTaskCard
                key={t.gid}
                task={t}
                cancellingGid={cancellingGid}
                onCancel={handleCancelTask}
                onSwitchToLibrary={onSwitchToLibrary}
              />
            ))}
            {finishedTasks.slice(0, 8).map((t) => (
              <DownloadTaskCard
                key={t.gid}
                task={t}
                cancellingGid={cancellingGid}
                onCancel={handleCancelTask}
                onSwitchToLibrary={onSwitchToLibrary}
              />
            ))}
          </div>
        )}
      </section>

      {activeAlbum && (
        <RemoteAlbumModal
          album={activeAlbum}
          busy={queueBusy}
          onClose={() => setActiveAlbum(null)}
          onDownloadAlbum={(album, opts) =>
            queueTask({
              source: album.source,
              query_or_url: album.target_url,
              title:
                opts.selectedIndices && album.tracks?.length
                  ? `${album.title} (${opts.selectedIndices.length} track${opts.selectedIndices.length === 1 ? "" : "s"})`
                  : album.title,
              quality: opts.quality,
              force: opts.force,
              selected_indices: opts.selectedIndices ?? null,
            })
          }
          onDownloadWebTrack={(track, album, quality, force) =>
            queueTask({
              source: "web",
              query_or_url: track.target_url,
              title: `${track.title}${album.title ? ` (${album.title})` : ""}`,
              quality,
              force,
            })
          }
        />
      )}
    </div>
  );
}
