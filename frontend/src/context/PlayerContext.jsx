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

export function PlayerProvider({ children }) {
  // Single persistent HTML5 Audio element across the entire session
  const audioRef = useRef(null);
  if (!audioRef.current) {
    const el = new Audio();
    el.preload = "metadata";
    audioRef.current = el;
  }

  const [queue, setQueue] = useState([]);
  const [originalQueue, setOriginalQueue] = useState([]);
  const [currentIndex, setCurrentIndex] = useState(-1);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isBuffering, setIsBuffering] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(() => {
    const raw = localStorage.getItem("wv_volume");
    if (raw === null || raw === "") return 1;
    const saved = Number(raw);
    return Number.isFinite(saved) && saved > 0 && saved <= 1 ? saved : 1;
  });
  const [muted, setMuted] = useState(false);
  const [shuffle, setShuffle] = useState(false);
  const [repeatMode, setRepeatMode] = useState("off"); // "off" | "all" | "one"
  const [autoplayRandom, setAutoplayRandom] = useState(() => {
    const saved = localStorage.getItem("wv_autoplay");
    return saved === null ? true : saved === "true";
  });
  const [queueOpen, setQueueOpen] = useState(false);
  const [playerError, setPlayerError] = useState(null);

  const stateRef = useRef({ queue, currentIndex, repeatMode, shuffle, autoplayRandom });
  stateRef.current = { queue, currentIndex, repeatMode, shuffle, autoplayRandom };
  const prefetchTimerRef = useRef(null);
  const autoplayLockRef = useRef(false);

  const currentSong = currentIndex >= 0 && currentIndex < queue.length ? queue[currentIndex] : null;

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

  const loadAndPlaySong = useCallback(async (song) => {
    const audio = audioRef.current;
    if (!song) return;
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
      }
    }
  }, [scheduleNextPrefetch]);

  const playSong = useCallback(
    (song, list = null) => {
      if (!song) return;
      const sourceList = list && list.length > 0 ? list : [song];
      setOriginalQueue(sourceList);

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
    (songs, { shuffle: startShuffled = false } = {}) => {
      if (!songs || songs.length === 0) return;
      setOriginalQueue(songs);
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
    if (audio.paused) {
      try {
        setPlayerError(null);
        setIsBuffering(true);
        const streamUrl = `/api/songs/${currentSong.id}/stream`;
        if (!audio.src) {
          audio.src = streamUrl;
        } else if (audio.error) {
          audio.load();
        }
        await audio.play();
        setIsPlaying(true);
      } catch (err) {
        setIsBuffering(false);
        if (err && err.name === "AbortError") return;
        setPlayerError(err?.message || "Unable to start audio playback.");
      }
    } else {
      audio.pause();
      setIsPlaying(false);
    }
  }, [currentSong]);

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
    const clamped = Math.max(0, Math.min(seconds, audio.duration || seconds));
    audio.currentTime = clamped;
    setCurrentTime(clamped);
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
  }, []);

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
      setQueue((prev) => {
        const { queue: nextQ, currentIndex: nextIdx } = removeSongAtIndex(
          prev,
          stateRef.current.currentIndex,
          index
        );
        setCurrentIndex(nextIdx);
        if (nextQ.length === 0) {
          audioRef.current.pause();
          audioRef.current.removeAttribute("src");
          setIsPlaying(false);
          setCurrentTime(0);
          setDuration(0);
        } else if (index === stateRef.current.currentIndex && nextIdx >= 0) {
          loadAndPlaySong(nextQ[nextIdx]);
        }
        return nextQ;
      });
    },
    [loadAndPlaySong]
  );

  const clearQueue = useCallback(() => {
    audioRef.current.pause();
    audioRef.current.removeAttribute("src");
    setQueue([]);
    setOriginalQueue([]);
    setCurrentIndex(-1);
    setIsPlaying(false);
    setCurrentTime(0);
    setDuration(0);
    setPlayerError(null);
  }, []);

  const jumpToQueueIndex = useCallback(
    (index) => {
      const target = queue[index];
      if (!target) return;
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

    const onTimeUpdate = () => setCurrentTime(audio.currentTime || 0);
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
    const onPause = () => setIsPlaying(false);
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
      const cur = stateRef.current.queue[stateRef.current.currentIndex];
      if (cur) {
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
          }
        } catch {
          // Ignore probe failure and fall back to audio.error message
        }
      }
      const code = audio.error?.code;
      if (code === 2) {
        setPlayerError("Network interruption while streaming track.");
      } else if (code === 3 || code === 4) {
        setPlayerError("Track could not be played (file unavailable, deleted on Telegram, or unsupported codec).");
      } else {
        setPlayerError("Audio playback error occurred.");
      }
    };

    audio.addEventListener("timeupdate", onTimeUpdate);
    audio.addEventListener("durationchange", onDurationChange);
    audio.addEventListener("waiting", onWaiting);
    audio.addEventListener("canplay", onCanPlay);
    audio.addEventListener("playing", onPlaying);
    audio.addEventListener("pause", onPause);
    audio.addEventListener("ended", onEnded);
    audio.addEventListener("error", onError);

    return () => {
      if (prefetchTimerRef.current) {
        clearTimeout(prefetchTimerRef.current);
      }
      audio.removeEventListener("timeupdate", onTimeUpdate);
      audio.removeEventListener("durationchange", onDurationChange);
      audio.removeEventListener("waiting", onWaiting);
      audio.removeEventListener("canplay", onCanPlay);
      audio.removeEventListener("playing", onPlaying);
      audio.removeEventListener("pause", onPause);
      audio.removeEventListener("ended", onEnded);
      audio.removeEventListener("error", onError);
    };
  }, [loadAndPlaySong, continueWithRandomSongs]);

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
