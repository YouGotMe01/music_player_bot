import { useEffect, useState } from "react";
import { Search, X } from "lucide-react";
import { api } from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { SongTable } from "../components/SongTable";

export function SearchPage({ onToggleFavorite, onAddToPlaylistClick }) {
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState([]);
  const [showSuggestions, setShowSuggestions] = useState(false);
  const [results, setResults] = useState([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const limit = 25;

  // Debounced search & suggestions
  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setResults([]);
      setTotal(0);
      setSuggestions([]);
      setOffset(0);
      return;
    }

    const timer = setTimeout(async () => {
      setLoading(true);
      setError("");
      try {
        const [searchRes, suggRes] = await Promise.all([
          api.searchSongs(trimmed, { limit, offset }),
          offset === 0 ? api.searchSuggestions(trimmed) : Promise.resolve([]),
        ]);
        setResults(searchRes.items || []);
        setTotal(searchRes.total || 0);
        if (offset === 0) setSuggestions(suggRes || []);
      } catch (err) {
        setError(err.message || "Search failed");
      } finally {
        setLoading(false);
      }
    }, 250);

    return () => clearTimeout(timer);
  }, [query, offset]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h1 className="page-title">Search</h1>
          <p className="page-subtitle">Search by song title, artist, album, or filename</p>
        </div>
      </div>

      <div className="search-box-wrap" style={{ marginBottom: 22 }}>
        <div className="search-input-row">
          <Search size={17} className="search-icon" />
          <input
            type="search"
            className="search-input"
            aria-label="Search songs"
            placeholder="What do you want to listen to?"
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
        <EmptyState
          title="Search your local Telegram index"
          description="Instant full-text search across titles, artists, albums, and filenames."
        />
      ) : loading ? (
        <div>
          <div className="skeleton-row" />
          <div className="skeleton-row" />
        </div>
      ) : results.length === 0 ? (
        <EmptyState
          title={`No matches for "${query}"`}
          description="Try fewer words or check spelling."
        />
      ) : (
        <div>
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
        </div>
      )}
    </div>
  );
}
