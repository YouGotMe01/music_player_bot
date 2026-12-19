import { useEffect, useRef } from "react";
import { usePlayer } from "../context/PlayerContext";

export function isInsideTelegramMiniApp(tgApp) {
  return Boolean(
    tgApp && (tgApp.initData || (tgApp.platform && tgApp.platform !== "unknown"))
  );
}

export function TelegramMiniAppBridge({
  route,
  onNavigate,
  playerExpanded = false,
  onClosePlayer = null,
}) {
  const { isPlaying } = usePlayer();
  const actionsRef = useRef({ route, onNavigate, playerExpanded, onClosePlayer });
  actionsRef.current = { route, onNavigate, playerExpanded, onClosePlayer };

  // Keep native Mini App bottom buttons hidden and register BackButton handler
  useEffect(() => {
    const tgApp = window.Telegram?.WebApp;
    if (!isInsideTelegramMiniApp(tgApp)) return;

    tgApp.MainButton?.hide?.();
    tgApp.SecondaryButton?.hide?.();

    const onBackClick = () => {
      if (actionsRef.current.playerExpanded && actionsRef.current.onClosePlayer) {
        actionsRef.current.onClosePlayer();
        return;
      }
      const r = actionsRef.current.route;
      if (r.startsWith("playlist:")) {
        actionsRef.current.onNavigate("playlists");
      } else if (r.startsWith("album:")) {
        actionsRef.current.onNavigate("search");
      } else {
        actionsRef.current.onNavigate("home");
      }
    };

    tgApp.BackButton?.onClick?.(onBackClick);

    return () => {
      tgApp.BackButton?.offClick?.(onBackClick);
      tgApp.MainButton?.hide?.();
      tgApp.SecondaryButton?.hide?.();
      tgApp.BackButton?.hide?.();
    };
  }, []);

  // Sync Mini App header BackButton visibility with current route or fullscreen player
  useEffect(() => {
    const tgApp = window.Telegram?.WebApp;
    if (!isInsideTelegramMiniApp(tgApp) || !tgApp.BackButton) return;
    if (route === "home" && !playerExpanded) {
      tgApp.BackButton.hide();
    } else {
      tgApp.BackButton.show();
    }
  }, [route, playerExpanded]);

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
