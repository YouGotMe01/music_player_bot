import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import {
  appendRandomSongsToQueue,
  buildMediaMetadataPayload,
  buildShuffledQueueKeepingFirst,
  getNextTrackIndex,
  getPrevTrackIndex,
  insertSongNext,
  removeSongAtIndex,
} from "../utils/playerLogic";

const PlayerContext = createContext(null);
const PLAYER_STATE_STORAGE_KEY = "wv_player_state";

function readStoredSnapshot() {
  try {
    const raw = localStorage.getItem(PLAYER_STATE_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

export function PlayerProvider({ children }) {
  // Single persistent HTML5 Audio element across the entire session
  const audioRef = useRef(null);
  if (!audioRef.current) {
    const el = new Audio();
    el.preload = "metadata";
    audioRef.current = el;
  }

  const initialSnapshotRef = useRef(undefined);
  if (initialSnapshotRef.current === undefined) {
    initialSnapshotRef.current = readStoredSnapshot();
  }
  const snap = initialSnapshotRef.current;
  const hasInitialQueue = Boolean(snap && !snap.cleared && Array.isArray(snap.queue) && snap.queue.length > 0);
  const clampedInitialIdx = hasInitialQueue
    ? Math.max(0, Math.min(Number(snap.currentIndex) || 0, snap.queue.length - 1))
    : -1;
  const initialSong = hasInitialQueue ? snap.queue[clampedInitialIdx] : null;
  const initialPos = hasInitialQueue && Number.isFinite(Number(snap.positionSeconds))
    ? Math.max(0, Number(snap.positionSeconds))
    : 0;

  const [queue, setQueue] = useState(hasInitialQueue ? snap.queue : []);
  const [originalQueue, setOriginalQueue] = useState(
    hasInitialQueue && Array.isArray(snap.originalQueue) && snap.originalQueue.length > 0
      ? snap.originalQueue
      : hasInitialQueue
      ? snap.queue
      : []
  );
  const [currentIndex, setCurrentIndex] = useState(clampedInitialIdx);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isBuffering, setIsBuffering] = useState(false);
  const [currentTime, setCurrentTime] = useState(initialPos);
  const [duration, setDuration] = useState(initialSong?.duration || 0);
  const [volume, setVolume] = useState(() => {
    const raw = localStorage.getItem("wv_volume");
    if (raw === null || raw === "") return 1;
    const saved = Number(raw);
    return Number.isFinite(saved) && saved > 0 && saved <= 1 ? saved : 1;
  });
  const [muted, setMuted] = useState(false);
  const [shuffle, setShuffle] = useState(Boolean(snap?.shuffle));
  const [repeatMode, setRepeatMode] = useState(
    snap?.repeatMode === "all" || snap?.repeatMode === "one" ? snap.repeatMode : "off"
  );
  const [autoplayRandom, setAutoplayRandom] = useState(() => {
    const saved = localStorage.getItem("wv_autoplay");
    return saved === null ? true : saved === "true";
  });
  const [playbackContext, setPlaybackContext] = useState(() =>
    snap?.playbackContext && (snap.playbackContext.playlistId || snap.playbackContext.name)
      ? snap.playbackContext
      : null
  );
  const [queueOpen, setQueueOpen] = useState(false);
  const [playerError, setPlayerError] = useState(null);

  const stateRef = useRef({
    queue,
    originalQueue,
    currentIndex,
    currentTime,
    repeatMode,
    shuffle,
    autoplayRandom,
    playbackContext,
  });
  stateRef.current = {
    queue,
    originalQueue,
    currentIndex,
    currentTime,
    repeatMode,
    shuffle,
    autoplayRandom,
    playbackContext,
  };
  const prefetchTimerRef = useRef(null);
  const autoplayLockRef = useRef(false);
  const pendingSeekRef = useRef(initialPos);
  const compatTriedSongIdRef = useRef(null);
  const hasInteractedRef = useRef(false);
  const clearedByUserRef = useRef(false);
  const lastRemoteSaveMsRef = useRef(0);
  const lastLocalSaveMsRef = useRef(0);

  const currentSong = currentIndex >= 0 && currentIndex < queue.length ? queue[currentIndex] : null;

  const persistPlaybackState = useCallback(
    ({ positionOverride = null, keepalive = false, remote = true, cleared = false } = {}) => {
      const audio = audioRef.current;
      const st = stateRef.current;
      const curSong =
        st.currentIndex >= 0 && st.currentIndex < st.queue.length ? st.queue[st.currentIndex] : null;
      const audioLoaded = Boolean(audio.getAttribute("src")) && audio.readyState > 0;
      const resolvedPos =
        positionOverride !== null
          ? Math.max(0, positionOverride)
          : audioLoaded
          ? audio.currentTime || 0
          : st.currentTime || 0;

      const snapshot = {
        queue: st.queue,
        originalQueue: st.originalQueue,
        currentIndex: st.currentIndex,
        positionSeconds: resolvedPos,
        shuffle: st.shuffle,
        repeatMode: st.repeatMode,
        playbackContext: st.playbackContext,
        cleared,
        updatedAt: Date.now(),
      };
      try {
        localStorage.setItem(PLAYER_STATE_STORAGE_KEY, JSON.stringify(snapshot));
      } catch {
        // Ignore storage quota errors
      }

      if (!remote) return;

      const payload = {
        queue_song_ids: st.queue.map((s) => s.id),
        original_queue_song_ids: st.originalQueue.map((s) => s.id),
        current_index: st.currentIndex,
        current_song_id: curSong?.id ?? null,
        position_seconds: resolvedPos,
        shuffle: st.shuffle,
        repeat_mode: st.repeatMode,
        context_playlist_id: st.playbackContext?.playlistId ?? null,
        context_name: st.playbackContext?.name ?? null,
        cleared,
      };

      if (keepalive && typeof fetch === "function") {
        fetch("/api/history/state", {
          method: "PUT",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
          keepalive: true,
        }).catch(() => {});
      } else {
        api.savePlaybackState(payload).catch(() => {});
      }
    },
    []
  );

  // Hydrate last played song / playlist queue & resume timestamp from server on app startup
  useEffect(() => {
    let active = true;
    api
      .getPlaybackState()
      .then((serverState) => {
        if (!active || hasInteractedRef.current || !serverState) return;
        const localSnap = initialSnapshotRef.current;
        const localUpdatedAt = Number(localSnap?.updatedAt || 0);
        const serverUpdatedAt = Number(serverState.updated_at || 0);

        if (!serverState.queue || serverState.queue.length === 0) {
          if (serverUpdatedAt > localUpdatedAt) {
            try {
              localStorage.setItem(
                PLAYER_STATE_STORAGE_KEY,
                JSON.stringify({ queue: [], cleared: true, updatedAt: Date.now() })
              );
            } catch {
              // Ignore storage error
            }
            setQueue([]);
            setOriginalQueue([]);
            setCurrentIndex(-1);
            setCurrentTime(0);
            setDuration(0);
            pendingSeekRef.current = 0;
          }
          return;
        }

        // Prefer server state if local storage is empty or another device updated more recently
        if (!localSnap || localSnap.cleared || serverUpdatedAt >= localUpdatedAt) {
          const nextQueue = serverState.queue;
          const nextOrig =
            serverState.original_queue?.length > 0 ? serverState.original_queue : nextQueue;
          const nextIdx = Math.max(0, Math.min(serverState.current_index ?? 0, nextQueue.length - 1));
          const nextSong = nextQueue[nextIdx];
          const nextPos = Math.max(0, Number(serverState.position_seconds || 0));
          const nextCtx =
            serverState.context_playlist_id || serverState.context_name
              ? {
                  playlistId: serverState.context_playlist_id ?? null,
                  name: serverState.context_name ?? null,
                }
              : null;

          setQueue(nextQueue);
          setOriginalQueue(nextOrig);
          setCurrentIndex(nextIdx);
          setShuffle(Boolean(serverState.shuffle));
          setRepeatMode(serverState.repeat_mode || "off");
          setPlaybackContext(nextCtx);
          setCurrentTime(nextPos);
          setDuration(nextSong?.duration || 0);
          pendingSeekRef.current = nextPos;
          try {
            localStorage.setItem(
              PLAYER_STATE_STORAGE_KEY,
              JSON.stringify({
                queue: nextQueue,
                originalQueue: nextOrig,
                currentIndex: nextIdx,
                positionSeconds: nextPos,
                shuffle: Boolean(serverState.shuffle),
                repeatMode: serverState.repeat_mode || "off",
                playbackContext: nextCtx,
                cleared: false,
                updatedAt: serverUpdatedAt || Date.now(),
              })
            );
          } catch {
            // Ignore storage error
          }
        }
      })
      .catch(() => {});

    return () => {
      active = false;
    };
  }, []);

  // Persist queue/track/shuffle/repeat changes once user has interacted
  useEffect(() => {
    if (!hasInteractedRef.current) return;
    if (clearedByUserRef.current && queue.length === 0) {
      clearedByUserRef.current = false;
      persistPlaybackState({ positionOverride: 0, cleared: true });
      return;
    }
    if (queue.length > 0) {
      persistPlaybackState({ cleared: false });
    }
  }, [queue, originalQueue, currentIndex, shuffle, repeatMode, playbackContext, persistPlaybackState]);

  const scheduleNextPrefetch = useCallback((songId) => {
    if (prefetchTimerRef.current) {
      clearTimeout(prefetchTimerRef.current);
      prefetchTimerRef.current = null;
    }
    prefetchTimerRef.current = setTimeout(() => {
      const { queue: q, currentIndex: idx, repeatMode: rep } = stateRef.current;
      const cur = q[idx];
      if (!cur || cur.id !== songId) return;
      const nextIdx = getNextTrackIndex(idx, q.length, rep);
      if (nextIdx !== -1 && nextIdx !== idx && q[nextIdx]) {
        api.prefetchSong(q[nextIdx].id).catch(() => {});
      }
    }, 1500);
  }, []);

  const handlePlaybackFailure = useCallback(
    async (songOverride = null, { fromPlayPromise = false } = {}) => {
      const audio = audioRef.current;
      const cur =
        songOverride || stateRef.current.queue[stateRef.current.currentIndex];
      const currentSrc = audio.getAttribute("src") || "";
      const isCompatSrc = currentSrc.includes("compat=mp3");
      const code = audio.error?.code;

      if (cur && !isCompatSrc && compatTriedSongIdRef.current !== cur.id) {
        try {
          const probe = await fetch(`/api/songs/${cur.id}/stream`, {
            headers: { Range: "bytes=0-0" },
            credentials: "include",
          });
          if (!probe.ok) {
            const data = await probe.json().catch(() => null);
            if (data?.detail) {
              setPlayerError(data.detail);
              return;
            }
          } else {
            compatTriedSongIdRef.current = cur.id;
            const resumeAt = Math.max(pendingSeekRef.current || 0, audio.currentTime || 0);
            if (resumeAt > 0) {
              pendingSeekRef.current = resumeAt;
            }
            setPlayerError(null);
            setIsBuffering(true);
            audio.src = `/api/songs/${cur.id}/stream?compat=mp3`;
            try {
              await audio.play();
              setIsPlaying(true);
              api.recordHistory(cur.id, false).catch(() => {});
              scheduleNextPrefetch(cur.id);
              return;
            } catch (retryErr) {
              setIsPlaying(false);
              setIsBuffering(false);
              if (retryErr && retryErr.name === "AbortError") return;
              if (retryErr && retryErr.name === "NotAllowedError") {
                setPlayerError("Tap Play to resume audio playback.");
                return;
              }
            }
          }
        } catch {
          // Ignore probe failure and fall through to error formatting
        }
      } else if (cur && isCompatSrc) {
        try {
          const probe = await fetch(`/api/songs/${cur.id}/stream?compat=mp3`, {
            headers: { Range: "bytes=0-0" },
            credentials: "include",
          });
          if (!probe.ok) {
            const data = await probe.json().catch(() => null);
            if (data?.detail) {
              setPlayerError(data.detail);
              return;
            }
          }
        } catch {
          // Ignore probe error
        }
      } else if (fromPlayPromise && compatTriedSongIdRef.current === cur?.id) {
        // Already triggered compat retry from onError listener
        return;
      }

      if (code === 2) {
        setPlayerError("Network interruption while streaming track.");
      } else if (code === 3 || code === 4 || fromPlayPromise) {
        setPlayerError(
          `Track "${cur?.title || "audio"}" could not be played (${code ? `code ${code}, ` : ""}${cur?.filename || "unsupported format"}).`
        );
      } else {
        setPlayerError("Audio playback error occurred.");
      }
    },
    [scheduleNextPrefetch]
  );

  const loadAndPlaySong = useCallback(async (song) => {
    const audio = audioRef.current;
    if (!song) return;
    pendingSeekRef.current = 0;
    compatTriedSongIdRef.current = null;
    setPlayerError(null);
    setIsBuffering(true);
    setCurrentTime(0);
    setDuration(song.duration || 0);

    const streamUrl = `/api/songs/${song.id}/stream`;
    if (audio.src !== new URL(streamUrl, window.location.origin).href) {
      audio.src = streamUrl;
    } else if (audio.error) {
      audio.load();
    }

    try {
      await audio.play();
      setIsPlaying(true);
      api.recordHistory(song.id, false).catch(() => {});
      scheduleNextPrefetch(song.id);
    } catch (err) {
      setIsPlaying(false);
      setIsBuffering(false);
      if (err && err.name === "AbortError") {
        return;
      }
      if (err && err.name === "NotAllowedError") {
        setPlayerError("Browser blocked automatic playback. Click Play to start.");
        return;
      }
      if (err && err.name === "NotSupportedError") {
        await handlePlaybackFailure(song, { fromPlayPromise: true });
      }
    }
  }, [handlePlaybackFailure, scheduleNextPrefetch]);

  const playSong = useCallback(
    (song, list = null, context = null) => {
      if (!song) return;
      hasInteractedRef.current = true;
      clearedByUserRef.current = false;
      const sourceList = list && list.length > 0 ? list : [song];
      setOriginalQueue(sourceList);
      setPlaybackContext(
        context && (context.playlistId || context.name)
          ? { playlistId: context.playlistId ?? null, name: context.name ?? null }
          : null
      );

      if (stateRef.current.shuffle) {
        const shuffled = buildShuffledQueueKeepingFirst(sourceList, song);
        setQueue(shuffled);
        setCurrentIndex(0);
      } else {
        const idx = sourceList.findIndex((s) => s.id === song.id);
        setQueue(sourceList);
        setCurrentIndex(idx >= 0 ? idx : 0);
      }
      loadAndPlaySong(song);
    },
    [loadAndPlaySong]
  );

  const playPlaylist = useCallback(
    (songs, { shuffle: startShuffled = false, playlistId = null, contextName = null } = {}) => {
      if (!songs || songs.length === 0) return;
      hasInteractedRef.current = true;
      clearedByUserRef.current = false;
      setOriginalQueue(songs);
      setPlaybackContext(
        playlistId || contextName
          ? { playlistId: playlistId ?? null, name: contextName ?? null }
          : null
      );
      if (startShuffled) {
        setShuffle(true);
        const shuffled = buildShuffledQueueKeepingFirst(songs, null);
        setQueue(shuffled);
        setCurrentIndex(0);
        loadAndPlaySong(shuffled[0]);
      } else {
        setShuffle(false);
        setQueue(songs);
        setCurrentIndex(0);
        loadAndPlaySong(songs[0]);
      }
    },
    [loadAndPlaySong]
  );

  const togglePlayPause = useCallback(async () => {
    const audio = audioRef.current;
    if (!currentSong) return;
    hasInteractedRef.current = true;
    if (audio.paused) {
      try {
        setPlayerError(null);
        setIsBuffering(true);
        const hadSrc = Boolean(audio.getAttribute("src"));
        const streamUrl = `/api/songs/${currentSong.id}/stream`;
        if (!hadSrc) {
          compatTriedSongIdRef.current = null;
          audio.src = streamUrl;
        } else if (audio.error) {
          compatTriedSongIdRef.current = null;
          audio.src = streamUrl;
          audio.load();
        }
        await audio.play();
        setIsPlaying(true);
        if (!hadSrc) {
          api.recordHistory(currentSong.id, false).catch(() => {});
          scheduleNextPrefetch(currentSong.id);
        }
      } catch (err) {
        setIsBuffering(false);
        if (err && err.name === "AbortError") return;
        if (err && err.name === "NotSupportedError") {
          await handlePlaybackFailure(currentSong, { fromPlayPromise: true });
          return;
        }
        setPlayerError(err?.message || "Unable to start audio playback.");
      }
    } else {
      audio.pause();
      setIsPlaying(false);
    }
  }, [currentSong, handlePlaybackFailure, scheduleNextPrefetch]);

  const continueWithRandomSongs = useCallback(async () => {
    if (autoplayLockRef.current) return;
    autoplayLockRef.current = true;
    try {
      const { queue: q, currentIndex: idx } = stateRef.current;
      const cur = q[idx];
      const randomSongs = await api.getRandomSongs({
        limit: 10,
        excludeIds: q.map((s) => s.id),
        lastSongId: cur?.id ?? null,
      });
      if (!randomSongs || randomSongs.length === 0) {
        setIsPlaying(false);
        return;
      }
      const { queue: nextQueue, firstNewIndex } = appendRandomSongsToQueue(q, randomSongs);
      if (firstNewIndex < 0 || !nextQueue[firstNewIndex]) {
        setIsPlaying(false);
        return;
      }
      hasInteractedRef.current = true;
      setQueue(nextQueue);
      setOriginalQueue(nextQueue);
      setCurrentIndex(firstNewIndex);
      await loadAndPlaySong(nextQueue[firstNewIndex]);
    } catch {
      setIsPlaying(false);
    } finally {
      autoplayLockRef.current = false;
    }
  }, [loadAndPlaySong]);

  const playNextTrack = useCallback(() => {
    hasInteractedRef.current = true;
    const { queue: q, currentIndex: idx, repeatMode: rep, autoplayRandom: auto } = stateRef.current;
    const nextIdx = getNextTrackIndex(idx, q.length, rep);
    if (nextIdx === -1) {
      if (auto && q.length > 0) {
        continueWithRandomSongs();
      } else {
        setIsPlaying(false);
      }
      return;
    }
    if (rep === "one" && nextIdx === idx) {
      audioRef.current.currentTime = 0;
      audioRef.current.play().catch(() => {});
      return;
    }
    setCurrentIndex(nextIdx);
    loadAndPlaySong(q[nextIdx]);
  }, [loadAndPlaySong, continueWithRandomSongs]);

  const playPrevTrack = useCallback(() => {
    hasInteractedRef.current = true;
    const audio = audioRef.current;
    const { queue: q, currentIndex: idx, repeatMode: rep } = stateRef.current;
    const prevIdx = getPrevTrackIndex(idx, q.length, rep, audio.currentTime);
    if (prevIdx === -1) return;
    if (prevIdx === idx) {
      audio.currentTime = 0;
      if (audio.paused) {
        audio.play().catch(() => {});
      }
      return;
    }
    setCurrentIndex(prevIdx);
    loadAndPlaySong(q[prevIdx]);
  }, [loadAndPlaySong]);

  const seekTo = useCallback((seconds) => {
    const audio = audioRef.current;
    if (!Number.isFinite(seconds)) return;
    hasInteractedRef.current = true;
    const st = stateRef.current;
    const cur = st.queue[st.currentIndex];
    const maxDur =
      Number.isFinite(audio.duration) && audio.duration > 0
        ? audio.duration
        : cur?.duration || seconds;
    const clamped = Math.max(0, Math.min(seconds, maxDur));

    if (!audio.getAttribute("src") || audio.readyState === 0) {
      pendingSeekRef.current = clamped;
    } else {
      pendingSeekRef.current = 0;
      audio.currentTime = clamped;
    }
    setCurrentTime(clamped);
    persistPlaybackState({ positionOverride: clamped });

    if ("mediaSession" in navigator && typeof navigator.mediaSession.setPositionState === "function") {
      const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
      if (dur > 0) {
        try {
          navigator.mediaSession.setPositionState({
            duration: dur,
            playbackRate: audio.playbackRate || 1,
            position: Math.min(clamped, dur),
          });
        } catch {
          // Ignore unsupported position state
        }
      }
    }
  }, [persistPlaybackState]);

  const setVolumeLevel = useCallback((val) => {
    const clamped = Math.max(0, Math.min(1, val));
    setVolume(clamped);
    setMuted(clamped === 0);
    audioRef.current.volume = clamped;
    audioRef.current.muted = clamped === 0;
    localStorage.setItem("wv_volume", String(clamped));
  }, []);

  const toggleMute = useCallback(() => {
    const audio = audioRef.current;
    const isCurrentlyMuted = muted || volume === 0;
    if (isCurrentlyMuted) {
      const restored = volume > 0 ? volume : 1;
      setVolume(restored);
      setMuted(false);
      audio.volume = restored;
      audio.muted = false;
      localStorage.setItem("wv_volume", String(restored));
    } else {
      setMuted(true);
      audio.muted = true;
    }
  }, [muted, volume]);

  const toggleShuffle = useCallback(() => {
    hasInteractedRef.current = true;
    setShuffle((prev) => {
      const next = !prev;
      const cur = stateRef.current.queue[stateRef.current.currentIndex];
      if (next && stateRef.current.queue.length > 1) {
        const shuffled = buildShuffledQueueKeepingFirst(
          originalQueue.length > 0 ? originalQueue : stateRef.current.queue,
          cur
        );
        setQueue(shuffled);
        setCurrentIndex(cur ? 0 : -1);
      } else if (!next && originalQueue.length > 0) {
        setQueue(originalQueue);
        const restoredIdx = cur ? originalQueue.findIndex((s) => s.id === cur.id) : 0;
        setCurrentIndex(restoredIdx >= 0 ? restoredIdx : 0);
      }
      return next;
    });
  }, [originalQueue]);

  const cycleRepeat = useCallback(() => {
    hasInteractedRef.current = true;
    setRepeatMode((prev) => (prev === "off" ? "all" : prev === "all" ? "one" : "off"));
  }, []);

  const toggleAutoplayRandom = useCallback(() => {
    setAutoplayRandom((prev) => {
      const next = !prev;
      localStorage.setItem("wv_autoplay", String(next));
      return next;
    });
  }, []);

  const addToQueue = useCallback((song) => {
    if (!song) return;
    hasInteractedRef.current = true;
    clearedByUserRef.current = false;
    setQueue((prev) => {
      if (prev.length === 0) {
        setCurrentIndex(0);
        return [song];
      }
      return [...prev, song];
    });
    setOriginalQueue((prev) => [...prev, song]);
  }, []);

  const playNextInQueue = useCallback((song) => {
    if (!song) return;
    hasInteractedRef.current = true;
    clearedByUserRef.current = false;
    setQueue((prev) => {
      const { queue: nextQ, currentIndex: nextIdx } = insertSongNext(
        prev,
        stateRef.current.currentIndex,
        song
      );
      setCurrentIndex(nextIdx);
      return nextQ;
    });
  }, []);

  const removeFromQueue = useCallback(
    (index) => {
      hasInteractedRef.current = true;
      setQueue((prev) => {
        const { queue: nextQ, currentIndex: nextIdx } = removeSongAtIndex(
          prev,
          stateRef.current.currentIndex,
          index
        );
        setCurrentIndex(nextIdx);
        if (nextQ.length === 0) {
          clearedByUserRef.current = true;
          audioRef.current.pause();
          audioRef.current.removeAttribute("src");
          setIsPlaying(false);
          setCurrentTime(0);
          setDuration(0);
          pendingSeekRef.current = 0;
        } else if (index === stateRef.current.currentIndex && nextIdx >= 0) {
          loadAndPlaySong(nextQ[nextIdx]);
        }
        return nextQ;
      });
    },
    [loadAndPlaySong]
  );

  const clearQueue = useCallback(() => {
    hasInteractedRef.current = true;
    clearedByUserRef.current = true;
    pendingSeekRef.current = 0;
    audioRef.current.pause();
    audioRef.current.removeAttribute("src");
    setQueue([]);
    setOriginalQueue([]);
    setCurrentIndex(-1);
    setPlaybackContext(null);
    setIsPlaying(false);
    setCurrentTime(0);
    setDuration(0);
    setPlayerError(null);
  }, []);

  const jumpToQueueIndex = useCallback(
    (index) => {
      const target = queue[index];
      if (!target) return;
      hasInteractedRef.current = true;
      clearedByUserRef.current = false;
      setCurrentIndex(index);
      loadAndPlaySong(target);
    },
    [queue, loadAndPlaySong]
  );

  const updateSongFavoriteState = useCallback((songId, isFav) => {
    const patch = (arr) => arr.map((s) => (s.id === songId ? { ...s, is_favorite: isFav } : s));
    setQueue(patch);
    setOriginalQueue(patch);
  }, []);

  // Wire persistent HTML5 audio events once
  useEffect(() => {
    const audio = audioRef.current;
    audio.volume = volume;
    audio.muted = muted;

    const onLoadedMetadata = () => {
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        setDuration(audio.duration);
      }
      const pending = pendingSeekRef.current;
      if (pending > 0) {
        pendingSeekRef.current = 0;
        const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : pending;
        const target = Math.max(0, Math.min(pending, dur > 1 ? dur - 0.5 : dur));
        audio.currentTime = target;
        setCurrentTime(target);
      }
    };
    const onTimeUpdate = () => {
      const curSec = audio.currentTime || 0;
      setCurrentTime(curSec);
      const now = Date.now();
      if (stateRef.current.queue.length > 0 && now - lastLocalSaveMsRef.current >= 3000) {
        lastLocalSaveMsRef.current = now;
        const shouldRemote = now - lastRemoteSaveMsRef.current >= 10000;
        if (shouldRemote) lastRemoteSaveMsRef.current = now;
        persistPlaybackState({ positionOverride: curSec, remote: shouldRemote });
      }
    };
    const onDurationChange = () => {
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        setDuration(audio.duration);
      }
    };
    const onWaiting = () => setIsBuffering(true);
    const onCanPlay = () => setIsBuffering(false);
    const onPlaying = () => {
      setIsBuffering(false);
      setIsPlaying(true);
    };
    const onPause = () => {
      setIsPlaying(false);
      if (hasInteractedRef.current && stateRef.current.queue.length > 0) {
        persistPlaybackState({ positionOverride: audio.currentTime || 0 });
      }
    };
    const onEnded = () => {
      const { queue: q, currentIndex: idx, repeatMode: rep, autoplayRandom: auto } =
        stateRef.current;
      const finishedSong = q[idx];
      if (finishedSong) {
        api.recordHistory(finishedSong.id, true).catch(() => {});
      }
      if (rep === "one") {
        audio.currentTime = 0;
        audio.play().catch(() => {});
        return;
      }
      const nextIdx = getNextTrackIndex(idx, q.length, rep);
      if (nextIdx !== -1) {
        setCurrentIndex(nextIdx);
        loadAndPlaySong(q[nextIdx]);
      } else if (auto && q.length > 0) {
        continueWithRandomSongs();
      } else {
        setIsPlaying(false);
      }
    };
    const onError = async () => {
      setIsPlaying(false);
      setIsBuffering(false);
      await handlePlaybackFailure();
    };

    const onVisibilityOrHide = () => {
      if (
        (document.visibilityState === "hidden" || !document.hasFocus()) &&
        hasInteractedRef.current &&
        stateRef.current.queue.length > 0
      ) {
        persistPlaybackState({ keepalive: true });
      }
    };

    audio.addEventListener("loadedmetadata", onLoadedMetadata);
    audio.addEventListener("timeupdate", onTimeUpdate);
    audio.addEventListener("durationchange", onDurationChange);
    audio.addEventListener("waiting", onWaiting);
    audio.addEventListener("canplay", onCanPlay);
    audio.addEventListener("playing", onPlaying);
    audio.addEventListener("pause", onPause);
    audio.addEventListener("ended", onEnded);
    audio.addEventListener("error", onError);
    window.addEventListener("pagehide", onVisibilityOrHide);
    document.addEventListener("visibilitychange", onVisibilityOrHide);

    return () => {
      if (prefetchTimerRef.current) {
        clearTimeout(prefetchTimerRef.current);
      }
      audio.removeEventListener("loadedmetadata", onLoadedMetadata);
      audio.removeEventListener("timeupdate", onTimeUpdate);
      audio.removeEventListener("durationchange", onDurationChange);
      audio.removeEventListener("waiting", onWaiting);
      audio.removeEventListener("canplay", onCanPlay);
      audio.removeEventListener("playing", onPlaying);
      audio.removeEventListener("pause", onPause);
      audio.removeEventListener("ended", onEnded);
      audio.removeEventListener("error", onError);
      window.removeEventListener("pagehide", onVisibilityOrHide);
      document.removeEventListener("visibilitychange", onVisibilityOrHide);
    };
  }, [handlePlaybackFailure, loadAndPlaySong, continueWithRandomSongs, persistPlaybackState]);

  // Sync OS / mobile notification center & lock-screen controls via Media Session API
  useEffect(() => {
    if (!("mediaSession" in navigator)) return;
    const ms = navigator.mediaSession;
    const audio = audioRef.current;

    if (!currentSong) {
      ms.metadata = null;
      ms.playbackState = "none";
      return;
    }

    if (typeof MediaMetadata !== "undefined") {
      const payload = buildMediaMetadataPayload(currentSong, window.location.origin);
      ms.metadata = new MediaMetadata(payload);
    }
    ms.playbackState = isPlaying ? "playing" : "paused";

    const dur = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
    if (dur > 0 && typeof ms.setPositionState === "function") {
      try {
        ms.setPositionState({
          duration: dur,
          playbackRate: audio.playbackRate || 1,
          position: Math.max(0, Math.min(audio.currentTime || 0, dur)),
        });
      } catch {
        // Ignore browser-specific setPositionState constraints
      }
    }
  }, [currentSong, isPlaying, duration]);

  useEffect(() => {
    if (!("mediaSession" in navigator)) return;
    const ms = navigator.mediaSession;
    const handlers = [
      [
        "play",
        () => {
          if (audioRef.current.paused) togglePlayPause();
        },
      ],
      [
        "pause",
        () => {
          if (!audioRef.current.paused) {
            audioRef.current.pause();
            setIsPlaying(false);
          }
        },
      ],
      ["previoustrack", () => playPrevTrack()],
      ["nexttrack", () => playNextTrack()],
      [
        "seekto",
        (details) => {
          if (typeof details?.seekTime === "number") seekTo(details.seekTime);
        },
      ],
      [
        "seekbackward",
        (details) => {
          const offset = details?.seekOffset || 10;
          seekTo((audioRef.current.currentTime || 0) - offset);
        },
      ],
      [
        "seekforward",
        (details) => {
          const offset = details?.seekOffset || 10;
          seekTo((audioRef.current.currentTime || 0) + offset);
        },
      ],
      [
        "stop",
        () => {
          audioRef.current.pause();
          seekTo(0);
          setIsPlaying(false);
        },
      ],
    ];

    for (const [action, fn] of handlers) {
      try {
        ms.setActionHandler(action, fn);
      } catch {
        // Ignore actions unsupported on this platform
      }
    }

    return () => {
      for (const [action] of handlers) {
        try {
          ms.setActionHandler(action, null);
        } catch {
          // Ignore cleanup errors
        }
      }
    };
  }, [togglePlayPause, playPrevTrack, playNextTrack, seekTo]);

  // Global keyboard shortcut: Space to play/pause when not typing in an input
  useEffect(() => {
    const onKeyDown = (e) => {
      const tag = e.target?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || e.target?.isContentEditable) return;
      if (e.code === "Space" && stateRef.current.currentIndex >= 0) {
        e.preventDefault();
        togglePlayPause();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [togglePlayPause]);

  return (
    <PlayerContext.Provider
      value={{
        queue,
        currentIndex,
        currentSong,
        playbackContext,
        isPlaying,
        isBuffering,
        currentTime,
        duration,
        volume,
        muted,
        shuffle,
        repeatMode,
        autoplayRandom,
        toggleAutoplayRandom,
        queueOpen,
        setQueueOpen,
        playerError,
        clearError: () => setPlayerError(null),
        playSong,
        playPlaylist,
        togglePlayPause,
        playNextTrack,
        playPrevTrack,
        seekTo,
        setVolumeLevel,
        toggleMute,
        toggleShuffle,
        cycleRepeat,
        addToQueue,
        playNextInQueue,
        removeFromQueue,
        clearQueue,
        jumpToQueueIndex,
        updateSongFavoriteState,
      }}
    >
      {children}
    </PlayerContext.Provider>
  );
}

export function usePlayer() {
  const ctx = useContext(PlayerContext);
  if (!ctx) throw new Error("usePlayer must be used inside PlayerProvider");
  return ctx;
}
