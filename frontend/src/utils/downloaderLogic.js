/** Pure helpers for TG Bot /search parity and download queue status tracking. */

const SPOTIFY_URL_RE =
  /^(?:https?:\/\/open\.spotify\.com\/(?:intl-[a-z-]+\/)?(?:track|album|playlist|artist)\/[A-Za-z0-9]+|spotify:(?:track|album|playlist|artist):[A-Za-z0-9]+)/i;

const YOUTUBE_URL_RE =
  /^https?:\/\/(?:www\.|music\.|m\.)?(?:youtube\.com|youtu\.be)\//i;

/** Detect whether input text is a direct Spotify, YouTube Music, or Masstamilan URL. */
export function detectMusicUrlKind(rawInput) {
  const text = (rawInput || "").trim();
  if (!text) return null;
  if (SPOTIFY_URL_RE.test(text)) return "spotify";
  if (YOUTUBE_URL_RE.test(text)) return "web";
  if (text.startsWith("http://") || text.startsWith("https://")) {
    try {
      const host = new URL(text).hostname.toLowerCase();
      if (host.includes("masstamilan.")) return "masstamilan";
    } catch {
      return null;
    }
  }
  return null;
}

/** Return true if any task in the list is still running or queued. */
export function hasActiveDownloadTasks(tasks) {
  return (tasks || []).some((t) => t.status === "queued" || t.status === "running");
}

/** Return GIDs that were previously active and just finished with new uploaded tracks. */
export function findNewlyCompletedUploadGids(previousActiveGids, nextTasks) {
  if (!previousActiveGids || previousActiveGids.size === 0) return [];
  return (nextTasks || [])
    .filter(
      (t) =>
        previousActiveGids.has(t.gid) &&
        t.status === "completed" &&
        Number(t.uploaded_tracks || 0) > 0
    )
    .map((t) => t.gid);
}

/** Map backend task source identifier into a friendly UI label. */
export function formatDownloadSourceLabel(source) {
  if (source === "masstamilan") return "Masstamilan";
  if (source === "web") return "YouTube Music";
  if (source === "spotify") return "Spotify";
  return source || "Download";
}

/** Format Masstamilan/YouTube quality codes for buttons and badges. */
export function formatQualityLabel(quality) {
  switch (quality) {
    case "flac":
      return "FLAC (Best)";
    case "320":
      return "320kbps MP3";
    case "128":
      return "128kbps MP3";
    case "zip":
      return "320kbps ZIP";
    case "zip128":
      return "128kbps ZIP";
    default:
      return "Auto (Best)";
  }
}
