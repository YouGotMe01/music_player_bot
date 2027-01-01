/**
 * Lightweight REST API client using HTTP-only session cookies.
 */

export class ApiError extends Error {
  constructor(message, status, detail = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function request(path, options = {}) {
  const { body, headers = {}, ...rest } = options;
  const init = {
    credentials: "include",
    headers: {
      ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
      ...headers,
    },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
    ...rest,
  };

  const res = await fetch(path, init);
  if (res.status === 204) {
    return null;
  }

  let data = null;
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await res.json().catch(() => null);
  }

  if (!res.ok) {
    const msg = (data && data.detail) || `Request failed (${res.status})`;
    throw new ApiError(msg, res.status, data);
  }
  return data;
}

export const api = {
  // Auth
  login: (username, password) =>
    request("/api/auth/login", { method: "POST", body: { username, password } }),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  me: () => request("/api/auth/me"),

  // Library & Songs
  getLibrary: ({ sort = "recent", limit = 50, offset = 0 } = {}) =>
    request(`/api/library?sort=${encodeURIComponent(sort)}&limit=${limit}&offset=${offset}`),
  getRecentlyAdded: (limit = 16) =>
    request(`/api/library/recently-added?limit=${limit}`),
  getRandomSongs: ({ limit = 10, excludeIds = [], lastSongId = null } = {}) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (excludeIds.length > 0) {
      params.set("exclude_ids", excludeIds.slice(-200).join(","));
    }
    if (lastSongId !== null && lastSongId !== undefined) {
      params.set("last_song_id", String(lastSongId));
    }
    return request(`/api/library/random?${params.toString()}`);
  },
  getLibraryStats: () => request("/api/library/stats"),
  triggerSync: ({ fullRescan = false, wait = false } = {}) =>
    request(`/api/library/sync?wait=${wait}`, {
      method: "POST",
      body: { full_rescan: fullRescan },
    }),

  searchSongs: (q, { limit = 50, offset = 0 } = {}) =>
    request(`/api/search?q=${encodeURIComponent(q)}&limit=${limit}&offset=${offset}`),
  searchSuggestions: (q) =>
    request(`/api/search/suggestions?q=${encodeURIComponent(q)}`),
  getAlbums: ({ q = "", limit = 40, offset = 0 } = {}) =>
    request(`/api/albums?q=${encodeURIComponent(q)}&limit=${limit}&offset=${offset}`),
  getAlbumDetail: (name) =>
    request(`/api/albums/detail?name=${encodeURIComponent(name)}`),
  prefetchSong: (songId) =>
    request(`/api/songs/${songId}/prefetch`, { method: "POST" }),

  // Playlists
  getPlaylists: () => request("/api/playlists"),
  createPlaylist: (name, description = "") =>
    request("/api/playlists", { method: "POST", body: { name, description } }),
  getPlaylist: (id) => request(`/api/playlists/${id}`),
  updatePlaylist: (id, patch) =>
    request(`/api/playlists/${id}`, { method: "PATCH", body: patch }),
  deletePlaylist: (id) => request(`/api/playlists/${id}`, { method: "DELETE" }),
  addSongToPlaylist: (playlistId, songId) =>
    request(`/api/playlists/${playlistId}/songs`, {
      method: "POST",
      body: { song_id: songId },
    }),
  removeSongFromPlaylist: (playlistId, songId) =>
    request(`/api/playlists/${playlistId}/songs/${songId}`, { method: "DELETE" }),
  reorderPlaylist: (playlistId, songIds) =>
    request(`/api/playlists/${playlistId}/reorder`, {
      method: "PUT",
      body: { song_ids: songIds },
    }),
  duplicatePlaylist: (playlistId) =>
    request(`/api/playlists/${playlistId}/duplicate`, { method: "POST" }),
  markPlaylistPlayed: (playlistId) =>
    request(`/api/playlists/${playlistId}/played`, { method: "POST" }),
  favoritePlaylist: (playlistId) =>
    request(`/api/playlists/${playlistId}/favorite`, { method: "POST" }),
  unfavoritePlaylist: (playlistId) =>
    request(`/api/playlists/${playlistId}/favorite`, { method: "DELETE" }),

  // Favorites
  getFavorites: () => request("/api/favorites"),
  addFavorite: (songId) => request(`/api/favorites/${songId}`, { method: "POST" }),
  removeFavorite: (songId) => request(`/api/favorites/${songId}`, { method: "DELETE" }),

  // History & Playback State
  getHistory: ({ limit = 25, unique = false } = {}) =>
    request(`/api/history?limit=${limit}&unique=${unique}`),
  recordHistory: (songId, completed = false) =>
    request("/api/history", { method: "POST", body: { song_id: songId, completed } }),
  getPlaybackState: () => request("/api/history/state"),
  savePlaybackState: (state) =>
    request("/api/history/state", { method: "PUT", body: state }),

  // Downloader (/search & uploads)
  searchOnlineMusic: (q, { source = "auto", limit = 8 } = {}) =>
    request(
      `/api/downloader/search?q=${encodeURIComponent(q)}&source=${encodeURIComponent(source)}&limit=${limit}`
    ),
  getRemoteAlbumDetail: (source, target) =>
    request(
      `/api/downloader/album?source=${encodeURIComponent(source)}&target=${encodeURIComponent(target)}`
    ),
  getDownloadTasks: () => request("/api/downloader/tasks"),
  createDownloadTask: ({
    source = "auto",
    query_or_url,
    title = null,
    quality = "auto",
    force = false,
    selected_indices = null,
  }) =>
    request("/api/downloader/tasks", {
      method: "POST",
      body: {
        source,
        query_or_url,
        ...(title ? { title } : {}),
        quality,
        force,
        ...(selected_indices !== null ? { selected_indices } : {}),
      },
    }),
  cancelDownloadTask: (gid) =>
    request(`/api/downloader/tasks/${encodeURIComponent(gid)}`, { method: "DELETE" }),

  // System
  getSystemStatus: () => request("/api/system/status"),
  clearCache: () => request("/api/system/cache", { method: "DELETE" }),
};
