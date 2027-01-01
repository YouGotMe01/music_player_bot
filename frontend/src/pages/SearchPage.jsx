import { useEffect, useState } from "react";
import { CloudDownload, Disc3, Play, Search, X } from "lucide-react";
import { api } from "../api/client";
import { ArtworkImage } from "../components/ArtworkImage";
import { DownloaderPanel } from "../components/DownloaderPanel";
import { EmptyState } from "../components/EmptyState";
import { SongTable } from "../components/SongTable";
import { usePlayer } from "../context/PlayerContext";
import { hasActiveDownloadTasks } from "../utils/downloaderLogic";

function AlbumCardsGrid({ albums, onOpenAlbum, onPlayAlbum, playingAlbum }) {
  if (!albums || albums.length === 0) return null;
  return (
    <div className="album-grid">
      {albums.map((alb) => (
        <div key={alb.name} className="album-card">
          <button
            type="button"
            className="album-card-main"
            onClick={() => onOpenAlbum(alb.name)}
          >
            <div className="album-card-art-wrap">
              {alb.cover_song_id ? (
                <ArtworkImage
                  song={{ id: alb.cover_song_id, title: alb.name, has_artwork: true }}
                  size={120}
                />
              ) : (
                <div className="artwork-box" aria-hidden="true">
                  <Disc3 size={30} />
                </div>
              )}
            </div>
            <div className="album-card-title">{alb.name}</div>
            <div className="album-card-sub">
              {alb.subtitle ? `${alb.subtitle} · ` : ""}
              {alb.song_count} {alb.song_count === 1 ? "song" : "songs"}
            </div>
          </button>
          <button
            type="button"
            className="album-card-play"
            aria-label={`Play album ${alb.name}`}
            disabled={playingAlbum === alb.name}
            onClick={() => onPlayAlbum(alb.name)}
          >
            <Play size={14} fill="currentColor" style={{ marginLeft: 1 }} />
          </button>
        </div>
      ))}
    </div>
  );
}

export function SearchPage({
  refreshKey = 0,
  onToggleFavorite,
  onAddToPlaylistClick,
  onOpenAlbum,
  downloadTasks = [],
  onRefreshDownloadTasks,
}) {
  const { playPlaylist } = usePlayer();
  const [tab, setTab] = useState("library"); // "library" | "online"
  const [query, setQuery] = useState("");
  const [onlineInitialQuery, setOnlineInitialQuery] = useState("");
  const [autoSearchToken, setAutoSearchToken] = useState(0);
  const [suggestions, setSuggestions] = useState([]);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [results, setResults] = useState([]);
  const [albums, setAlbums] = useState([]);
  const [browseAlbums, setBrowseAlbums] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [playingAlbum, setPlayingAlbum] = useState("");
  const [error, setError] = useState("");
  const limit = 25;

  const activeDownloadCount = downloadTasks.filter(
    (t) => t.status === "queued" || t.status === "running"
  ).length;
  const downloadsActive = hasActiveDownloadTasks(downloadTasks);

  // Load top movie albums when search box is empty (or after uploads finish indexing)
  useEffect(() => {
    let active = true;
    api
      .getAlbums({ limit: 18 })
      .then((list) => {
        if (active) setBrowseAlbums(list || []);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [refreshKey]);

  // Refresh task list when entering Search -> Online Download
  useEffect(() => {
    if (tab === "online") {
      onRefreshDownloadTasks?.();
    }
  }, [tab, onRefreshDownloadTasks]);

  // Debounced search, movie albums & suggestions
  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setResults([]);
      setAlbums([]);
      setTotal(0);
      setSuggestions([]);
      setOffset(0);
      return;
    }

    const timer = setTimeout(async () => {
      setLoading(true);
      setError("");
      try {
        const [searchRes, suggRes, albumRes] = await Promise.all([
          api.searchSongs(trimmed, { limit, offset }),
          offset === 0 ? api.searchSuggestions(trimmed) : Promise.resolve([]),
          offset === 0 ? api.getAlbums({ q: trimmed, limit: 12 }) : Promise.resolve(albums),
        ]);
        setResults(searchRes.items || []);
        setTotal(searchRes.total || 0);
        if (offset === 0) {
          setSuggestions(suggRes || []);
          setAlbums(albumRes || []);
        }
      } catch (err) {
        setError(err.message || "Search failed");
      } finally {
        setLoading(false);
      }
    }, 250);

    return () => clearTimeout(timer);
  }, [query, offset, refreshKey]);

  const handlePlayAlbum = async (albumName) => {
    if (!albumName || playingAlbum === albumName) return;
    setPlayingAlbum(albumName);
    try {
      const detail = await api.getAlbumDetail(albumName);
      if (detail?.songs?.length > 0) {
        playPlaylist(detail.songs, { shuffle: false, contextName: albumName });
      }
    } catch (err) {
      setError(err.message || "Failed to play album");
    } finally {
      setPlayingAlbum("");
    }
  };

  const openOnlineSearchForQuery = (qText) => {
    const clean = (qText || "").trim();
    if (clean) {
      setOnlineInitialQuery(clean);
      setAutoSearchToken((t) => t + 1);
    }
    setTab("online");
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Search</h1>
          <p className="page-subtitle">
            {tab === "online"
              ? "Search Masstamilan & YouTube Music or paste Spotify/YouTube links to add songs to Telegram"
              : "Search your Telegram library or switch to Online Download (/search)"}
          </p>
        </div>
      </div>

      <div className="search-mode-tabs" role="tablist" aria-label="Search mode">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "library"}
          className={`search-mode-tab ${tab === "library" ? "active" : ""}`}
          onClick={() => setTab("library")}
        >
          <Search size={15} />
          <span>My Library</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "online"}
          className={`search-mode-tab ${tab === "online" ? "active" : ""}`}
          onClick={() => setTab("online")}
        >
          <CloudDownload size={15} />
          <span>Online Download (/search)</span>
          {downloadsActive && (
            <span className="tab-count-badge" aria-label={`${activeDownloadCount} active downloads`}>
              {activeDownloadCount}
            </span>
          )}
        </button>
      </div>

      {tab === "online" ? (
        <DownloaderPanel
          initialQuery={onlineInitialQuery}
          autoSearchToken={autoSearchToken}
          tasks={downloadTasks}
          onTasksChanged={onRefreshDownloadTasks}
          onSwitchToLibrary={(titleHint) => {
            if (typeof titleHint === "string") {
              const cleaned = titleHint
                .replace(/\s*\([^)]*track[s]?\)$/i, "")
                .replace(/\s*\(Original Motion Picture Soundtrack\)$/i, "")
                .trim();
              if (cleaned && !cleaned.startsWith("http") && !cleaned.startsWith("spotify:")) {
                setQuery(cleaned);
                setOffset(0);
              }
            }
            setTab("library");
          }}
        />
      ) : (
        <>

      <div className="search-box-wrap" style={{ marginBottom: 22 }}>
        <div className="search-input-row">
          <Search size={17} className="search-icon" />
          <input
            type="search"
            className="search-input"
            aria-label="Search songs"
            placeholder="Search songs, movies, or music directors..."
            value={query}
            onFocus={() => setShowSuggestions(true)}
            onBlur={() => setTimeout(() => setShowSuggestions(false), 150)}
            onChange={(e) => {
              setQuery(e.target.value);
              setOffset(0);
              setShowSuggestions(true);
            }}
          />
          {query && (
            <button
              type="button"
              className="search-clear-btn"
              aria-label="Clear search"
              onClick={() => {
                setQuery("");
                setResults([]);
                setAlbums([]);
                setSuggestions([]);
              }}
            >
              <X size={16} />
            </button>
          )}
        </div>

        {showSuggestions && suggestions.length > 0 && (
          <div className="suggestions-list" role="listbox" aria-label="Search suggestions">
            {suggestions.map((item) => (
              <button
                key={item}
                type="button"
                className="suggestion-item"
                onMouseDown={() => {
                  setQuery(item);
                  setOffset(0);
                  setShowSuggestions(false);
                }}
              >
                {item}
              </button>
            ))}
          </div>
        )}
      </div>

      {error && <div className="error-banner">{error}</div>}

      {!query.trim() ? (
        browseAlbums.length > 0 ? (
          <section className="section-block" data-testid="browse-albums-section">
            <h2 className="section-title">Movie Albums</h2>
            <AlbumCardsGrid
              albums={browseAlbums}
              onOpenAlbum={(name) => onOpenAlbum?.(name)}
              onPlayAlbum={handlePlayAlbum}
              playingAlbum={playingAlbum}
            />
          </section>
        ) : (
          <EmptyState
            title="Search your Isaimini library"
            description="Instant search across titles, movie albums, composers, artists, and filenames."
          />
        )
      ) : loading ? (
        <div>
          <div className="skeleton-row" />
          <div className="skeleton-row" />
        </div>
      ) : results.length === 0 && albums.length === 0 ? (
        <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <EmptyState
            title={`No matches for "${query}"`}
            description="Search online across Masstamilan & YouTube Music to download this directly to Telegram."
          />
          <div>
            <button
              type="button"
              className="btn-primary"
              onClick={() => openOnlineSearchForQuery(query)}
            >
              <CloudDownload size={16} />
              <span>Search online &amp; download &quot;{query.trim()}&quot;</span>
            </button>
          </div>
        </div>
      ) : (
        <div>
          {albums.length > 0 && (
            <section className="section-block" data-testid="search-albums-section">
              <h2 className="section-title">Albums</h2>
              <AlbumCardsGrid
                albums={albums}
                onOpenAlbum={(name) => onOpenAlbum?.(name)}
                onPlayAlbum={handlePlayAlbum}
                playingAlbum={playingAlbum}
              />
            </section>
          )}

          {results.length > 0 && (
            <section className="section-block" data-testid="search-songs-section">
              <h2 className="section-title">Songs</h2>
              <div style={{ marginBottom: 10, fontSize: 13, color: "var(--text-secondary)" }}>
                Showing {offset + 1}&ndash;{Math.min(offset + results.length, total)} of {total} results
              </div>
              <SongTable
                songs={results}
                onToggleFavorite={(s) =>
                  onToggleFavorite(s, (updated) =>
                    setResults((prev) => prev.map((x) => (x.id === updated.id ? updated : x)))
                  )
                }
                onAddToPlaylistClick={onAddToPlaylistClick}
              />
              {total > limit && (
                <div style={{ display: "flex", gap: 10, marginTop: 18 }}>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - limit))}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    className="btn-secondary"
                    disabled={offset + limit >= total}
                    onClick={() => setOffset(offset + limit)}
                  >
                    Next
                  </button>
                </div>
              )}
            </section>
          )}

          <div style={{ marginTop: 14 }}>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => openOnlineSearchForQuery(query)}
            >
              <CloudDownload size={15} />
              <span>Didn&apos;t find it? Search &amp; download &quot;{query.trim()}&quot; online</span>
            </button>
          </div>
        </div>
      )}
        </>
      )}
    </div>
  );
}
