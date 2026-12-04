import { useEffect, useState } from "react";
import { LogOut, RefreshCw, Trash2 } from "lucide-react";
import { api } from "../api/client";
import { formatBytes } from "../utils/format";

export function SettingsPage({ onLibrarySynced, onLogout, username }) {
  const [status, setStatus] = useState(null);
  const [stats, setStats] = useState(null);
  const [history, setHistory] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busyMsg, setBusyMsg] = useState("");
  const [error, setError] = useState("");

  const loadAll = async () => {
    setError("");
    try {
      const [sys, libStats, hist] = await Promise.all([
        api.getSystemStatus(),
        api.getLibraryStats(),
        api.getHistory({ limit: 15, unique: false }),
      ]);
      setStatus(sys);
      setStats(libStats);
      setHistory(hist || []);
    } catch (err) {
      setError(err.message || "Failed to load system status");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSync = async (fullRescan) => {
    setBusyMsg(fullRescan ? "Running full channel rescan..." : "Syncing new messages...");
    setError("");
    try {
      await api.triggerSync({ fullRescan, wait: true });
      await loadAll();
      onLibrarySynced();
    } catch (err) {
      setError(err.message || "Synchronization failed");
    } finally {
      setBusyMsg("");
    }
  };

  const handleClearCache = async () => {
    setBusyMsg("Clearing temporary audio cache...");
    setError("");
    try {
      await api.clearCache();
      await loadAll();
    } catch (err) {
      setError(err.message || "Failed to clear cache");
    } finally {
      setBusyMsg("");
    }
  };

  if (loading) return <div className="skeleton-row" />;

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Settings &amp; System</h1>
          <p className="page-subtitle">Telegram synchronization, cache quota, and listening history</p>
        </div>
        {onLogout && (
          <button type="button" className="btn-secondary" onClick={onLogout}>
            <LogOut size={14} />
            Logout ({username})
          </button>
        )}
      </div>

      {error && <div className="error-banner">{error}</div>}
      {busyMsg && (
        <div className="info-card" style={{ marginBottom: 16 }}>
          {busyMsg}
        </div>
      )}

      <div className="status-grid" style={{ marginBottom: 28 }}>
        <div className="info-card">
          <h2 className="section-title" style={{ marginBottom: 4 }}>Telegram Connection</h2>
          <div className="kv-row">
            <span className="kv-label">Status</span>
            <span className={`badge ${status?.telegram_connected ? "badge-ok" : "badge-warn"}`}>
              {status?.telegram_connected ? "Connected" : "Disconnected"}
            </span>
          </div>
          <div className="kv-row">
            <span className="kv-label">Mode</span>
            <span>{status?.telegram_mode || "unconfigured"}</span>
          </div>
          <div className="kv-row">
            <span className="kv-label">Account</span>
            <span>{status?.telegram_username ? `@${status.telegram_username}` : status?.telegram_account || "—"}</span>
          </div>
          <div className="kv-row">
            <span className="kv-label">Last Sync</span>
            <span>{status?.last_sync_at ? new Date(status.last_sync_at).toLocaleString() : "Never"}</span>
          </div>
          {status?.telegram_error && (
            <div style={{ fontSize: 12, color: "#ff8084" }}>{status.telegram_error}</div>
          )}

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 6 }}>
            <button
              type="button"
              className="btn-primary"
              disabled={Boolean(busyMsg)}
              onClick={() => handleSync(false)}
            >
              <RefreshCw size={14} />
              Incremental Sync
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={Boolean(busyMsg)}
              onClick={() => handleSync(true)}
            >
              Full Rescan
            </button>
          </div>
        </div>

        <div className="info-card">
          <h2 className="section-title" style={{ marginBottom: 4 }}>Connected Channels</h2>
          {status?.channels?.length ? (
            status.channels.map((ch) => (
              <div key={`${ch.chat_id}-${ch.title}`} className="kv-row">
                <span>{ch.title}</span>
                <span className={`badge ${ch.accessible ? "badge-ok" : "badge-warn"}`}>
                  {ch.accessible ? `ID ${ch.chat_id}` : ch.error || "Inaccessible"}
                </span>
              </div>
            ))
          ) : (
            <p style={{ fontSize: 13, color: "var(--text-secondary)", margin: 0 }}>
              No channels configured in TELEGRAM_CHANNEL_IDS.
            </p>
          )}
          <div className="kv-row" style={{ marginTop: 8 }}>
            <span className="kv-label">Indexed Tracks</span>
            <span>{stats?.available_songs ?? 0} available ({stats?.unavailable_songs ?? 0} unavailable)</span>
          </div>
        </div>

        <div className="info-card">
          <h2 className="section-title" style={{ marginBottom: 4 }}>Temporary Audio Cache</h2>
          <div className="kv-row">
            <span className="kv-label">Audio Cache Used</span>
            <span>
              {formatBytes(status?.cache?.used_bytes || 0)} / {formatBytes(status?.cache?.max_bytes || 0)}
            </span>
          </div>
          <div className="kv-row">
            <span className="kv-label">Cached Files</span>
            <span>{status?.cache?.file_count ?? 0}</span>
          </div>
          <div className="kv-row">
            <span className="kv-label">Artwork Cache</span>
            <span>{formatBytes(status?.cache?.artwork_bytes || 0)}</span>
          </div>
          <div className="kv-row">
            <span className="kv-label">App Version</span>
            <span>v{status?.app_version || "1.0.0"}</span>
          </div>

          <div style={{ marginTop: 6 }}>
            <button
              type="button"
              className="btn-danger"
              disabled={Boolean(busyMsg)}
              onClick={handleClearCache}
            >
              <Trash2 size={14} />
              Clean Cache
            </button>
          </div>
        </div>
      </div>

      <section className="section-block">
        <h2 className="section-title">Listening History</h2>
        {history.length === 0 ? (
          <p style={{ color: "var(--text-secondary)", fontSize: 14 }}>No playback history recorded yet.</p>
        ) : (
          <div className="info-card">
            {history.map((entry) => (
              <div key={entry.id} className="kv-row">
                <span>
                  <strong>{entry.song.title}</strong> — {entry.song.artist}
                </span>
                <span className="kv-label">
                  {new Date(entry.played_at).toLocaleString()} {entry.completed ? "· Completed" : ""}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
