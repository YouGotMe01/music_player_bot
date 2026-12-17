import assert from "node:assert/strict";
import test from "node:test";
import {
  appendRandomSongsToQueue,
  buildMediaMetadataPayload,
  buildShuffledQueueKeepingFirst,
  getNextTrackIndex,
  getPrevTrackIndex,
  insertSongNext,
  removeSongAtIndex,
  selectComposerPlaylists,
  selectHomePlaylists,
} from "./playerLogic.js";

const tracks = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }];

test("shuffle keeps selected track first and preserves all items", () => {
  const result = buildShuffledQueueKeepingFirst(tracks, tracks[2], () => 0.25);
  assert.equal(result[0].id, 3);
  assert.equal(result.length, 4);
  assert.deepEqual(
    result.map((t) => t.id).sort((a, b) => a - b),
    [1, 2, 3, 4]
  );
});

test("repeat logic handles off, all, and one modes", () => {
  assert.equal(getNextTrackIndex(3, 4, "off"), -1);
  assert.equal(getNextTrackIndex(3, 4, "all"), 0);
  assert.equal(getNextTrackIndex(2, 4, "one"), 2);

  assert.equal(getPrevTrackIndex(0, 4, "off", 0), 0);
  assert.equal(getPrevTrackIndex(0, 4, "all", 0), 3);
  assert.equal(getPrevTrackIndex(2, 4, "off", 5), 2); // >3s restarts track
  assert.equal(getPrevTrackIndex(2, 4, "off", 1), 1);
});

test("queue play-next and removal adjust currentIndex cleanly", () => {
  const { queue, currentIndex } = insertSongNext(tracks, 1, { id: 99 });
  assert.deepEqual(
    queue.map((t) => t.id),
    [1, 2, 99, 3, 4]
  );
  assert.equal(currentIndex, 1);

  const afterRemoveBefore = removeSongAtIndex(queue, 2, 0);
  assert.equal(afterRemoveBefore.currentIndex, 1);

  const afterRemoveEmpty = removeSongAtIndex([{ id: 1 }], 0, 0);
  assert.deepEqual(afterRemoveEmpty.queue, []);
  assert.equal(afterRemoveEmpty.currentIndex, -1);
});

test("buildMediaMetadataPayload uses track artwork or fallback icon", () => {
  const withArt = buildMediaMetadataPayload(
    { id: 7, title: "Coolie", artist: "Anirudh", album: "OST", has_artwork: true },
    "https://music.example.com"
  );
  assert.equal(withArt.title, "Coolie");
  assert.equal(withArt.artwork[0].src, "https://music.example.com/api/songs/7/artwork");

  const withoutArt = buildMediaMetadataPayload(
    { id: 8, title: "Demo", has_artwork: false },
    "https://music.example.com"
  );
  assert.equal(withoutArt.artwork[0].src, "https://music.example.com/icon-192.png");
});

test("appendRandomSongsToQueue appends tracks and bounds old history", () => {
  const { queue, firstNewIndex } = appendRandomSongsToQueue(
    [{ id: 1 }, { id: 2 }, { id: 3 }],
    [{ id: 4 }, { id: 5 }],
    2
  );
  assert.deepEqual(
    queue.map((t) => t.id),
    [2, 3, 4, 5]
  );
  assert.equal(firstNewIndex, 2);
});

test("selectHomePlaylists prioritizes recently played playlists and falls back gracefully", () => {
  assert.deepEqual(selectHomePlaylists([]), []);

  const unplayed = [
    { id: 1, song_count: 0, last_played_at: null },
    { id: 2, song_count: 4, last_played_at: null },
    { id: 3, song_count: 2, last_played_at: null },
  ];
  assert.deepEqual(
    selectHomePlaylists(unplayed).map((p) => p.id),
    [2, 3]
  );

  const mixed = [
    { id: 1, song_count: 4, last_played_at: "2026-12-10T10:00:00Z" },
    { id: 2, song_count: 5, last_played_at: null },
    { id: 3, song_count: 2, last_played_at: "2026-12-12T10:00:00Z" },
  ];
  assert.deepEqual(
    selectHomePlaylists(mixed).map((p) => p.id),
    [3, 1]
  );
});

test("selectComposerPlaylists prioritizes favorites, then track count, keeping Unknown Composer last", () => {
  const pls = [
    { id: 1, name: "My Mix", auto_key: null, is_favorite: false, song_count: 10 },
    { id: 2, name: "Unknown Composer", auto_key: "composer:__unknown__", is_favorite: false, song_count: 20 },
    { id: 3, name: "Sushin Shyam", auto_key: "composer:sushin shyam", is_favorite: true, song_count: 4 },
    { id: 4, name: "Anirudh Ravichander", auto_key: "composer:anirudh ravichander", is_favorite: false, song_count: 9 },
  ];
  assert.deepEqual(
    selectComposerPlaylists(pls).map((p) => p.id),
    [3, 4, 2]
  );
});
