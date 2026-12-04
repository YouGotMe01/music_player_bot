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
    album: song.album || "WaveVault",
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
