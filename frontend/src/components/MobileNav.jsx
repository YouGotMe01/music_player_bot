import { Heart, Home, Library, ListMusic, Search, Settings } from "lucide-react";

export function MobileNav({ activeRoute, onNavigate, activeDownloadCount = 0 }) {
  const items = [
    { id: "home", label: "Home", Icon: Home },
    { id: "search", label: "Search", Icon: Search },
    { id: "library", label: "Library", Icon: Library },
    { id: "playlists", label: "Playlists", Icon: ListMusic },
    { id: "favorites", label: "Favorites", Icon: Heart },
    { id: "settings", label: "Settings", Icon: Settings },
  ];

  return (
    <nav className="mobile-nav" aria-label="Mobile navigation">
      {items.map(({ id, label, Icon }) => {
        const isActive =
          activeRoute === id ||
          (id === "playlists" && activeRoute.startsWith("playlist:")) ||
          (id === "search" && activeRoute.startsWith("album:"));
        return (
          <button
            key={id}
            type="button"
            aria-label={label}
            className={`mobile-nav-btn ${isActive ? "active" : ""}`}
            onClick={() => onNavigate(id)}
          >
            <span className="mobile-nav-icon-wrap">
              <Icon size={18} />
              {id === "search" && activeDownloadCount > 0 && (
                <span className="mobile-nav-badge" aria-hidden="true">
                  {activeDownloadCount}
                </span>
              )}
            </span>
            <span>{label}</span>
          </button>
        );
      })}
    </nav>
  );
}
