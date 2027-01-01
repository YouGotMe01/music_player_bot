import {
  Disc3,
  Heart,
  Home,
  Library,
  ListMusic,
  LogOut,
  Plus,
  Search,
  Settings,
} from "lucide-react";

export function Sidebar({
  activeRoute,
  onNavigate,
  playlists,
  onCreatePlaylist,
  onLogout,
  username,
  activeDownloadCount = 0,
}) {
  const customPlaylists = playlists.filter((pl) => !pl.auto_key);
  return (
    <aside className="sidebar" aria-label="Primary navigation">
      <div className="brand">
        <Disc3 size={24} className="brand-icon" />
        <span>Isaimini</span>
      </div>

      <nav className="nav-list">
        <button
          type="button"
          className={`nav-item ${activeRoute === "home" ? "active" : ""}`}
          onClick={() => onNavigate("home")}
        >
          <Home size={18} />
          <span>Home</span>
        </button>
        <button
          type="button"
          className={`nav-item ${activeRoute === "search" ? "active" : ""}`}
          aria-label="Search"
          onClick={() => onNavigate("search")}
        >
          <Search size={18} />
          <span>Search</span>
          {activeDownloadCount > 0 && (
            <span className="nav-badge" aria-hidden="true">
              {activeDownloadCount}
            </span>
          )}
        </button>
        <button
          type="button"
          className={`nav-item ${activeRoute === "library" ? "active" : ""}`}
          onClick={() => onNavigate("library")}
        >
          <Library size={18} />
          <span>Your Library</span>
        </button>
        <button
          type="button"
          className={`nav-item ${activeRoute === "favorites" ? "active" : ""}`}
          onClick={() => onNavigate("favorites")}
        >
          <Heart size={18} />
          <span>Favorites</span>
        </button>
      </nav>

      <div className="sidebar-section">
        <div className="sidebar-section-header">
          <button
            type="button"
            style={{ fontSize: "inherit", fontWeight: "inherit", letterSpacing: "inherit", textTransform: "inherit", color: "inherit" }}
            onClick={() => onNavigate("playlists")}
          >
            Playlists
          </button>
          <button
            type="button"
            className="icon-btn"
            aria-label="Create playlist"
            title="Create playlist"
            onClick={onCreatePlaylist}
          >
            <Plus size={16} />
          </button>
        </div>

        <div className="playlist-nav-scroll">
          {customPlaylists.length === 0 ? (
            <div style={{ padding: "8px 12px", fontSize: 12, color: "var(--text-muted)" }}>
              No playlists yet
            </div>
          ) : (
            customPlaylists.map((pl) => (
              <button
                key={pl.id}
                type="button"
                className={`nav-item ${activeRoute === `playlist:${pl.id}` ? "active" : ""}`}
                onClick={() => onNavigate(`playlist:${pl.id}`)}
                style={{ padding: "8px 12px", fontWeight: 500 }}
              >
                <ListMusic size={15} style={{ flexShrink: 0 }} />
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {pl.name}
                </span>
              </button>
            ))
          )}
        </div>
      </div>

      <div className="sidebar-footer">
        <button
          type="button"
          className={`nav-item ${activeRoute === "settings" ? "active" : ""}`}
          onClick={() => onNavigate("settings")}
        >
          <Settings size={17} />
          <span>Settings</span>
        </button>
        <button type="button" className="nav-item" onClick={onLogout}>
          <LogOut size={17} />
          <span>Logout ({username})</span>
        </button>
      </div>
    </aside>
  );
}
