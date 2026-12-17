import { useEffect, useRef } from "react";
import { usePlayer } from "../context/PlayerContext";

export function isInsideTelegramMiniApp(tgApp) {
  return Boolean(
    tgApp && (tgApp.initData || (tgApp.platform && tgApp.platform !== "unknown"))
  );
}

function truncateLabel(text, maxLen = 24) {
  if (!text) return "";
  return text.length > maxLen ? `${text.slice(0, maxLen - 1)}…` : text;
}

export function TelegramMiniAppBridge({ route, onNavigate }) {
  const { currentSong, isPlaying, togglePlayPause, playNextTrack } = usePlayer();
  const actionsRef = useRef({ togglePlayPause, playNextTrack, route, onNavigate });
  actionsRef.current = { togglePlayPause, playNextTrack, route, onNavigate };

  // Bind native Mini App bottom control buttons (Play/Pause + Next)
  useEffect(() => {
    const tgApp = window.Telegram?.WebApp;
    if (!isInsideTelegramMiniApp(tgApp)) return;

    const mainBtn = tgApp.MainButton;
    const secondaryBtn = tgApp.SecondaryButton;

    if (!currentSong) {
      mainBtn?.hide?.();
      secondaryBtn?.hide?.();
      return;
    }

    const title = truncateLabel(currentSong.title, 22);
    mainBtn?.setParams?.({
      text: isPlaying ? `⏸ Pause · ${title}` : `▶ Play · ${title}`,
      color: "#1db954",
      text_color: "#000000",
      is_active: true,
      is_visible: true,
    });
    mainBtn?.show?.();

    if (secondaryBtn) {
      secondaryBtn.setParams?.({
        text: "⏭ Next",
        color: "#282828",
        text_color: "#ffffff",
        position: "right",
        is_active: true,
        is_visible: true,
      });
      secondaryBtn.show?.();
    }
  }, [currentSong, isPlaying]);

  // Register stable click callbacks for MainButton, SecondaryButton, and BackButton
  useEffect(() => {
    const tgApp = window.Telegram?.WebApp;
    if (!isInsideTelegramMiniApp(tgApp)) return;

    const onMainClick = () => actionsRef.current.togglePlayPause();
    const onSecondaryClick = () => actionsRef.current.playNextTrack();
    const onBackClick = () => {
      const r = actionsRef.current.route;
      if (r.startsWith("playlist:")) {
        actionsRef.current.onNavigate("playlists");
      } else if (r.startsWith("album:")) {
        actionsRef.current.onNavigate("search");
      } else {
        actionsRef.current.onNavigate("home");
      }
    };

    tgApp.MainButton?.onClick?.(onMainClick);
    tgApp.SecondaryButton?.onClick?.(onSecondaryClick);
    tgApp.BackButton?.onClick?.(onBackClick);

    return () => {
      tgApp.MainButton?.offClick?.(onMainClick);
      tgApp.SecondaryButton?.offClick?.(onSecondaryClick);
      tgApp.BackButton?.offClick?.(onBackClick);
      tgApp.MainButton?.hide?.();
      tgApp.SecondaryButton?.hide?.();
      tgApp.BackButton?.hide?.();
    };
  }, []);

  // Sync Mini App header BackButton visibility with current route
  useEffect(() => {
    const tgApp = window.Telegram?.WebApp;
    if (!isInsideTelegramMiniApp(tgApp) || !tgApp.BackButton) return;
    if (route === "home") {
      tgApp.BackButton.hide();
    } else {
      tgApp.BackButton.show();
    }
  }, [route]);

  // Prevent accidental swipe-down closing while music is actively playing
  useEffect(() => {
    const tgApp = window.Telegram?.WebApp;
    if (!isInsideTelegramMiniApp(tgApp)) return;
    if (isPlaying) {
      tgApp.enableClosingConfirmation?.();
    } else {
      tgApp.disableClosingConfirmation?.();
    }
  }, [isPlaying]);

  return null;
}
