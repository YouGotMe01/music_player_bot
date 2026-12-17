import { Heart, Home, Library, ListMusic, Search, Settings } from "lucide-react";

export function MobileNav({ activeRoute, onNavigate }) {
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
            className={`mobile-nav-btn ${isActive ? "active" : ""}`}
            onClick={() => onNavigate(id)}
          >
            <Icon size={18} />
            <span>{label}</span>
          </button>
        );
      })}
    </nav>
  );
}
