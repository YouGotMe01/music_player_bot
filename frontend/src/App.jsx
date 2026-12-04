import { useCallback, useEffect, useState } from "react";
import { api } from "./api/client";
import { MobileNav } from "./components/MobileNav";
import { PlayerBar } from "./components/PlayerBar";
import { AddToPlaylistModal, CreatePlaylistModal } from "./components/PlaylistModal";
import { QueueDrawer } from "./components/QueueDrawer";
import { Sidebar } from "./components/Sidebar";
import { TelegramMiniAppBridge, isInsideTelegramMiniApp } from "./components/TelegramMiniAppBridge";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { PlayerProvider, usePlayer } from "./context/PlayerContext";
import { FavoritesPage } from "./pages/FavoritesPage";
import { HomePage } from "./pages/HomePage";
import { LibraryPage } from "./pages/LibraryPage";
import { LoginPage } from "./pages/LoginPage";
import { PlaylistDetailPage } from "./pages/PlaylistDetailPage";
import { PlaylistsPage } from "./pages/PlaylistsPage";
import { SearchPage } from "./pages/SearchPage";
import { SettingsPage } from "./pages/SettingsPage";

function AuthenticatedShell() {
  const { user, logout } = useAuth();
  const { playerError, clearError, updateSongFavoriteState } = usePlayer();
  const [route, setRoute] = useState("home");
  const [playlists, setPlaylists] = useState([]);
  const [createOpen, setCreateOpen] = useState(false);
  const [addSongTarget, setAddSongTarget] = useState(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const loadPlaylists = useCallback(async () => {
    try {
      const list = await api.getPlaylists();
      setPlaylists(list || []);
    } catch {
      // Ignore transient error
    }
  }, []);

  useEffect(() => {
    loadPlaylists();
  }, [loadPlaylists]);

  const handleToggleFavorite = async (song, onLocalUpdate = null) => {
    const nextFav = !song.is_favorite;
    if (nextFav) {
      await api.addFavorite(song.id);
    } else {
      await api.removeFavorite(song.id);
    }
    const updated = { ...song, is_favorite: nextFav };
    updateSongFavoriteState(song.id, nextFav);
    if (onLocalUpdate) onLocalUpdate(updated);
  };

  const handleCreatePlaylist = async (name, description) => {
    const created = await api.createPlaylist(name, description);
    await loadPlaylists();
    if (addSongTarget) {
      await api.addSongToPlaylist(created.id, addSongTarget.id);
      setAddSongTarget(null);
      await loadPlaylists();
    }
    setRoute(`playlist:${created.id}`);
  };

  const handleAddToPlaylistSelect = async (playlistId, songId) => {
    await api.addSongToPlaylist(playlistId, songId);
    setAddSongTarget(null);
    await loadPlaylists();
  };

  const handleDuplicatePlaylist = async (id) => {
    await api.duplicatePlaylist(id);
    await loadPlaylists();
  };

  const handleDeletePlaylist = async (id) => {
    await api.deletePlaylist(id);
    await loadPlaylists();
    if (route === `playlist:${id}`) setRoute("playlists");
  };

  const renderPage = () => {
    if (route === "home") {
      return (
        <HomePage
          refreshKey={refreshKey}
          onNavigate={setRoute}
          onToggleFavorite={handleToggleFavorite}
          onAddToPlaylistClick={setAddSongTarget}
        />
      );
    }
    if (route === "search") {
      return (
        <SearchPage
          onToggleFavorite={handleToggleFavorite}
          onAddToPlaylistClick={setAddSongTarget}
        />
      );
    }
    if (route === "library") {
      return (
        <LibraryPage
          refreshKey={refreshKey}
          onToggleFavorite={handleToggleFavorite}
          onAddToPlaylistClick={setAddSongTarget}
        />
      );
    }
    if (route === "favorites") {
      return (
        <FavoritesPage
          refreshKey={refreshKey}
          onToggleFavorite={handleToggleFavorite}
          onAddToPlaylistClick={setAddSongTarget}
        />
      );
    }
    if (route === "playlists") {
      return (
        <PlaylistsPage
          playlists={playlists}
          onOpenPlaylist={(id) => setRoute(`playlist:${id}`)}
          onCreatePlaylist={() => setCreateOpen(true)}
          onDuplicatePlaylist={handleDuplicatePlaylist}
          onDeletePlaylist={handleDeletePlaylist}
        />
      );
    }
    if (route.startsWith("playlist:")) {
      const pid = Number(route.split(":")[1]);
      return (
        <PlaylistDetailPage
          playlistId={pid}
          onToggleFavorite={handleToggleFavorite}
          onPlaylistChanged={loadPlaylists}
          onNavigate={setRoute}
        />
      );
    }
    if (route === "settings") {
      return (
        <SettingsPage
          onLibrarySynced={() => setRefreshKey((k) => k + 1)}
          onLogout={logout}
          username={user.username}
        />
      );
    }
    return null;
  };

  return (
    <div className="app-shell">
      <Sidebar
        activeRoute={route}
        onNavigate={setRoute}
        playlists={playlists}
        onCreatePlaylist={() => setCreateOpen(true)}
        onLogout={logout}
        username={user.username}
      />

      <main className="main-content">
        {playerError && (
          <div className="error-banner" role="alert">
            <span>{playerError}</span>
            <button type="button" className="btn-secondary" onClick={clearError}>
              Dismiss
            </button>
          </div>
        )}
        {renderPage()}
      </main>

      <PlayerBar onToggleFavorite={(song) => handleToggleFavorite(song)} />
      <MobileNav activeRoute={route} onNavigate={setRoute} />
      <QueueDrawer />
      <TelegramMiniAppBridge route={route} onNavigate={setRoute} />

      {createOpen && (
        <CreatePlaylistModal
          onClose={() => setCreateOpen(false)}
          onSubmit={handleCreatePlaylist}
        />
      )}

      {addSongTarget && (
        <AddToPlaylistModal
          song={addSongTarget}
          playlists={playlists}
          onSelect={handleAddToPlaylistSelect}
          onCreateNew={() => setCreateOpen(true)}
          onClose={() => setAddSongTarget(null)}
        />
      )}
    </div>
  );
}

function AppRouter() {
  const { user, loading } = useAuth();
  if (loading) {
    return (
      <div className="login-page">
        <div style={{ color: "var(--text-secondary)" }}>Loading WaveVault...</div>
      </div>
    );
  }
  if (!user) return <LoginPage />;
  return (
    <PlayerProvider>
      <AuthenticatedShell />
    </PlayerProvider>
  );
}

export default function App() {
  useEffect(() => {
    const tgApp = window.Telegram?.WebApp;
    if (!tgApp) return;

    tgApp.ready();
    tgApp.expand();
    tgApp.setHeaderColor?.("#121212");
    tgApp.setBackgroundColor?.("#121212");

    if (isInsideTelegramMiniApp(tgApp)) {
      tgApp.setBottomBarColor?.("#181818");
      tgApp.disableVerticalSwipes?.();

      const syncViewport = () => {
        if (tgApp.viewportStableHeight > 0) {
          document.documentElement.style.setProperty(
            "--app-height",
            `${tgApp.viewportStableHeight}px`
          );
        }
      };
      syncViewport();
      tgApp.onEvent?.("viewportChanged", syncViewport);
      return () => tgApp.offEvent?.("viewportChanged", syncViewport);
    }
  }, []);

  return (
    <AuthProvider>
      <AppRouter />
    </AuthProvider>
  );
}
