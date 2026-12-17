/**
 * Pure queue, shuffle, and repeat transition logic for the music player.
 */

export function shuffleArray(items, rng = Math.random) {
  const copy = [...items];
  for (let i = copy.length - 1; i > 0; i--) {
    const j = Math.floor(rng() * (i + 1));
    [copy[i], copy[j]] = [copy[j], copy[i]];
  }
  return copy;
}

export function buildShuffledQueueKeepingFirst(songs, anchorSong, rng = Math.random) {
  if (!songs || songs.length === 0) return [];
  if (!anchorSong) return shuffleArray(songs, rng);
  const others = songs.filter((s) => s.id !== anchorSong.id);
  return [anchorSong, ...shuffleArray(others, rng)];
}

export function getNextTrackIndex(currentIndex, queueLength, repeatMode) {
  if (queueLength <= 0) return -1;
  if (repeatMode === "one") return currentIndex;
  if (currentIndex + 1 < queueLength) return currentIndex + 1;
  if (repeatMode === "all") return 0;
  return -1;
}

export function getPrevTrackIndex(currentIndex, queueLength, repeatMode, currentTimeSec = 0) {
  if (queueLength <= 0) return -1;
  if (currentTimeSec > 3) return currentIndex;
  if (currentIndex - 1 >= 0) return currentIndex - 1;
  if (repeatMode === "all") return queueLength - 1;
  return 0;
}

export function insertSongNext(queue, currentIndex, song) {
  if (!queue || queue.length === 0 || currentIndex < 0) {
    return { queue: [song], currentIndex: 0 };
  }
  const next = [...queue];
  next.splice(currentIndex + 1, 0, song);
  return { queue: next, currentIndex };
}

export function removeSongAtIndex(queue, currentIndex, removeIndex) {
  if (removeIndex < 0 || removeIndex >= queue.length) {
    return { queue, currentIndex };
  }
  const next = queue.filter((_, idx) => idx !== removeIndex);
  if (next.length === 0) {
    return { queue: [], currentIndex: -1 };
  }
  let nextIdx = currentIndex;
  if (removeIndex < currentIndex) {
    nextIdx = currentIndex - 1;
  } else if (removeIndex === currentIndex) {
    nextIdx = Math.min(currentIndex, next.length - 1);
  }
  return { queue: next, currentIndex: nextIdx };
}

export function buildMediaMetadataPayload(song, origin = "") {
  if (!song) return null;
  const base = origin ? origin.replace(/\/$/, "") : "";
  const artwork = song.has_artwork
    ? [{ src: `${base}/api/songs/${song.id}/artwork`, sizes: "512x512", type: "image/jpeg" }]
    : [{ src: `${base}/icon-192.png`, sizes: "192x192", type: "image/png" }];
  return {
    title: song.title || "Untitled Track",
    artist: song.artist || "Unknown Artist",
    album: song.album || "Isaimini",
    artwork,
  };
}

export function appendRandomSongsToQueue(queue, randomSongs, maxHistoryKeep = 50) {
  if (!randomSongs || randomSongs.length === 0) {
    return { queue, firstNewIndex: -1 };
  }
  // Keep recent queue tail bounded so endless autoplay never leaks DOM/memory
  const trimmed =
    queue.length > maxHistoryKeep ? queue.slice(queue.length - maxHistoryKeep) : [...queue];
  const firstNewIndex = trimmed.length;
  return {
    queue: [...trimmed, ...randomSongs],
    firstNewIndex,
  };
}

export function selectHomePlaylists(playlists, maxCount = 6) {
  if (!Array.isArray(playlists) || playlists.length === 0) return [];
  const played = playlists
    .filter((p) => Boolean(p?.last_played_at))
    .sort((a, b) => new Date(b.last_played_at).getTime() - new Date(a.last_played_at).getTime());
  if (played.length > 0) {
    return played.slice(0, maxCount);
  }
  const customNonEmpty = playlists.filter((p) => !p?.auto_key && (p?.song_count || 0) > 0);
  if (customNonEmpty.length > 0) {
    return customNonEmpty.slice(0, Math.min(4, maxCount));
  }
  const customAll = playlists.filter((p) => !p?.auto_key);
  return customAll.slice(0, Math.min(4, maxCount));
}

export function selectComposerPlaylists(playlists, maxCount = 8) {
  if (!Array.isArray(playlists) || playlists.length === 0) return [];
  const composers = playlists.filter(
    (p) => typeof p?.auto_key === "string" && p.auto_key.startsWith("composer:") && (p?.song_count || 0) > 0
  );
  composers.sort((a, b) => {
    const aFav = a.is_favorite ? 0 : 1;
    const bFav = b.is_favorite ? 0 : 1;
    if (aFav !== bFav) return aFav - bFav;
    const aUnknown = a.auto_key === "composer:__unknown__" ? 1 : 0;
    const bUnknown = b.auto_key === "composer:__unknown__" ? 1 : 0;
    if (aUnknown !== bUnknown) return aUnknown - bUnknown;
    const countDiff = (b.song_count || 0) - (a.song_count || 0);
    if (countDiff !== 0) return countDiff;
    return String(a.name || "").localeCompare(String(b.name || ""));
  });
  const favCount = composers.filter((p) => p.is_favorite).length;
  return composers.slice(0, Math.max(maxCount, favCount));
}
