import { useEffect, useState } from "react";
import { Archive, CheckSquare, Disc3, Download, Square, X } from "lucide-react";

/** Modal showing remote Masstamilan or YouTube Music album tracks and quality/download options. */
export function RemoteAlbumModal({
  album,
  busy = false,
  onClose,
  onDownloadAlbum,
  onDownloadWebTrack,
}) {
  const [selectedIndices, setSelectedIndices] = useState([]);
  const [force, setForce] = useState(false);
  const [imgError, setImgError] = useState(false);

  useEffect(() => {
    setImgError(false);
    setForce(false);
    if (album?.source === "masstamilan" && Array.isArray(album.tracks)) {
      setSelectedIndices(album.tracks.map((tr) => tr.index));
    } else {
      setSelectedIndices([]);
    }
  }, [album]);

  useEffect(() => {
    if (!album) return undefined;
    const onKeyDown = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [album, onClose]);

  if (!album) return null;

  const isMass = album.source === "masstamilan";
  const tracks = album.tracks || [];
  const selectedSet = new Set(selectedIndices);
  const allSelected = tracks.length > 0 && selectedIndices.length === tracks.length;
  const noneSelected = isMass && tracks.length > 0 && selectedIndices.length === 0;

  const toggleIndex = (idx) => {
    setSelectedIndices((prev) =>
      prev.includes(idx) ? prev.filter((item) => item !== idx) : [...prev, idx].sort((a, b) => a - b)
    );
  };

  const handleToggleAll = () => {
    if (allSelected) {
      setSelectedIndices([]);
    } else {
      setSelectedIndices(tracks.map((tr) => tr.index));
    }
  };

  const triggerMassDownload = (quality) => {
    const isZip = quality === "zip" || quality === "zip128";
    const subset = !isZip && !allSelected && tracks.length > 0 ? selectedIndices : null;
    onDownloadAlbum(album, { quality, force, selectedIndices: subset });
  };

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={`${album.title} download options`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card remote-album-modal">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
          <div style={{ display: "flex", gap: 12, minWidth: 0, flex: 1 }}>
            <div className="remote-album-cover">
              {album.cover_url && !imgError ? (
                <img src={album.cover_url} alt={album.title} onError={() => setImgError(true)} />
              ) : (
                <div className="artwork-box" aria-hidden="true">
                  <Disc3 size={28} />
                </div>
              )}
            </div>
            <div style={{ minWidth: 0 }}>
              <span className="downloader-source-pill">
                {isMass ? "Masstamilan" : "YouTube Music"}
              </span>
              <h3 style={{ margin: "6px 0 4px", fontSize: 18, lineHeight: 1.25 }}>{album.title}</h3>
              <div style={{ fontSize: 12.5, color: "var(--text-secondary)", lineHeight: 1.4 }}>
                {album.year ? `${album.year} • ` : ""}
                {album.music_director || album.artist || "Album"}
                {album.starring ? ` • Cast: ${album.starring}` : ""}
              </div>
              <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
                {album.track_count || tracks.length} tracks
              </div>
            </div>
          </div>

          <button type="button" className="icon-btn" aria-label="Close modal" onClick={onClose}>
            <X size={18} />
          </button>
        </div>

        {tracks.length > 0 && (
          <div className="remote-track-section">
            <div className="remote-track-header">
              <span>
                Tracks {isMass ? `(${selectedIndices.length}/${tracks.length} selected)` : `(${tracks.length})`}
              </span>
              {isMass && (
                <button type="button" className="section-link-btn" onClick={handleToggleAll}>
                  {allSelected ? "Clear selection" : "Select all"}
                </button>
              )}
            </div>

            <div className="remote-track-list">
              {tracks.map((tr) => {
                const checked = selectedSet.has(tr.index);
                return (
                  <div key={`${tr.index}-${tr.title}`} className="remote-track-row">
                    {isMass ? (
                      <button
                        type="button"
                        className="remote-track-check"
                        aria-label={`Select ${tr.title}`}
                        aria-pressed={checked}
                        onClick={() => toggleIndex(tr.index)}
                      >
                        {checked ? <CheckSquare size={17} className="accent-text" /> : <Square size={17} />}
                      </button>
                    ) : (
                      <span className="remote-track-num">{tr.index + 1}</span>
                    )}

                    <div style={{ minWidth: 0, flex: 1 }}>
                      <div className="remote-track-title">{tr.title}</div>
                      <div className="remote-track-sub">
                        {[tr.singers, tr.duration_text].filter(Boolean).join(" • ")}
                      </div>
                    </div>

                    {!isMass && tr.target_url && onDownloadWebTrack && (
                      <button
                        type="button"
                        className="btn-secondary remote-track-dl-btn"
                        disabled={busy}
                        title={`Download ${tr.title}`}
                        onClick={() => onDownloadWebTrack(tr, album, "flac", force)}
                      >
                        <Download size={13} />
                        <span>FLAC</span>
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        <label className="downloader-force-check">
          <input
            type="checkbox"
            checked={force}
            onChange={(e) => setForce(e.target.checked)}
          />
          <span>Force re-upload (skip duplicate library check)</span>
        </label>

        {isMass ? (
          <div className="remote-quality-grid">
            {tracks.length > 0 && (
              <>
                <button
                  type="button"
                  className="btn-primary"
                  disabled={busy || noneSelected}
                  onClick={() => triggerMassDownload("320")}
                >
                  <Download size={15} />
                  <span>
                    320kbps {allSelected ? "All" : `(${selectedIndices.length})`}
                  </span>
                </button>
                <button
                  type="button"
                  className="btn-secondary"
                  disabled={busy || noneSelected}
                  onClick={() => triggerMassDownload("128")}
                >
                  <Download size={15} />
                  <span>
                    128kbps {allSelected ? "All" : `(${selectedIndices.length})`}
                  </span>
                </button>
              </>
            )}
            {album.has_zip_320 && (
              <button
                type="button"
                className="btn-secondary"
                disabled={busy || (!allSelected && tracks.length > 0)}
                title={!allSelected && tracks.length > 0 ? "Select all tracks for ZIP" : "Download full 320kbps ZIP"}
                onClick={() => triggerMassDownload("zip")}
              >
                <Archive size={15} />
                <span>320kbps ZIP</span>
              </button>
            )}
            {album.has_zip_128 && (
              <button
                type="button"
                className="btn-secondary"
                disabled={busy || (!allSelected && tracks.length > 0)}
                title={!allSelected && tracks.length > 0 ? "Select all tracks for ZIP" : "Download full 128kbps ZIP"}
                onClick={() => triggerMassDownload("zip128")}
              >
                <Archive size={15} />
                <span>128kbps ZIP</span>
              </button>
            )}
          </div>
        ) : (
          <div className="remote-quality-grid">
            <button
              type="button"
              className="btn-primary"
              disabled={busy}
              onClick={() => onDownloadAlbum(album, { quality: "flac", force })}
            >
              <Download size={15} />
              <span>FLAC (Best)</span>
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => onDownloadAlbum(album, { quality: "320", force })}
            >
              <Download size={15} />
              <span>320kbps MP3</span>
            </button>
            <button
              type="button"
              className="btn-secondary"
              disabled={busy}
              onClick={() => onDownloadAlbum(album, { quality: "128", force })}
            >
              <Download size={15} />
              <span>128kbps MP3</span>
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
