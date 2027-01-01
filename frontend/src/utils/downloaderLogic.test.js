import assert from "node:assert/strict";
import test from "node:test";
import {
  detectMusicUrlKind,
  findNewlyCompletedUploadGids,
  formatDownloadSourceLabel,
  formatQualityLabel,
  hasActiveDownloadTasks,
} from "./downloaderLogic.js";

test("detectMusicUrlKind classifies Spotify, YouTube, and Masstamilan URLs cleanly", () => {
  assert.equal(
    detectMusicUrlKind("https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC?si=abc"),
    "spotify"
  );
  assert.equal(detectMusicUrlKind("spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"), "spotify");
  assert.equal(detectMusicUrlKind("https://music.youtube.com/watch?v=dQw4w9WgXcQ"), "web");
  assert.equal(detectMusicUrlKind("https://youtu.be/dQw4w9WgXcQ"), "web");
  assert.equal(detectMusicUrlKind("https://www.masstamilan.dev/leo-2023-songs"), "masstamilan");
  assert.equal(detectMusicUrlKind("Anirudh Ravichander Leo"), null);
  assert.equal(detectMusicUrlKind(""), null);
});

test("hasActiveDownloadTasks and findNewlyCompletedUploadGids detect completion transitions", () => {
  const running = [
    { gid: "aaa11111", status: "running", uploaded_tracks: 0 },
    { gid: "bbb22222", status: "queued", uploaded_tracks: 0 },
  ];
  assert.equal(hasActiveDownloadTasks(running), true);

  const finished = [
    { gid: "aaa11111", status: "completed", uploaded_tracks: 3 },
    { gid: "bbb22222", status: "completed", uploaded_tracks: 0 },
    { gid: "ccc33333", status: "completed", uploaded_tracks: 5 },
  ];
  assert.equal(hasActiveDownloadTasks(finished), false);
  assert.deepEqual(
    findNewlyCompletedUploadGids(new Set(["aaa11111", "bbb22222"]), finished),
    ["aaa11111"]
  );
});

test("formatDownloadSourceLabel and formatQualityLabel return clear display labels", () => {
  assert.equal(formatDownloadSourceLabel("masstamilan"), "Masstamilan");
  assert.equal(formatDownloadSourceLabel("web"), "YouTube Music");
  assert.equal(formatDownloadSourceLabel("spotify"), "Spotify");
  assert.equal(formatQualityLabel("flac"), "FLAC (Best)");
  assert.equal(formatQualityLabel("zip128"), "128kbps ZIP");
});
