import { expect, test } from "@playwright/test";

test("full user journey: login, sync, library, search, playback, playlists, favorites, and queue", async ({
  page,
}) => {
  await page.goto("/");

  // 1. Login validation & authentication
  await expect(page.getByRole("heading", { name: "Isaimini" })).toBeVisible();
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill("wrongpass");
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByRole("alert")).toContainText("Invalid username or password");

  await page.getByLabel("Password").fill("password123");
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByRole("heading", { name: "Home" })).toBeVisible();

  // 2. Sync Telegram mock channel & verify library loads
  await Promise.all([
    page.waitForResponse((r) => r.url().includes("/api/library/sync") && r.ok()),
    page.getByRole("button", { name: "Sync Library" }).click(),
  ]);
  await expect(page.getByRole("heading", { name: "Recently Played", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Recently Added" })).toHaveCount(0);

  await page.getByRole("button", { name: "Your Library" }).click();
  await expect(page.getByRole("heading", { name: "Your Library" })).toBeVisible();
  await page.getByLabel("Sort songs").selectOption("title");
  await expect(page.getByText("Neon Horizon")).toBeVisible();
  await expect(page.getByText("Ocean Breeze")).toBeVisible();
  await expect(page.getByText("Starlight")).toBeVisible();

  // 3. Search
  await page.getByRole("button", { name: "Search" }).click();
  const searchInput = page.getByLabel("Search songs");
  await searchInput.fill("Starlight");
  await expect(page.getByText("Solar Echo")).toBeVisible();
  await expect(page.getByText("Neon Horizon")).toHaveCount(0);

  // 4. Play, Pause/Resume, Next/Prev, Seek, Volume, Shuffle
  await page.getByRole("button", { name: "Your Library" }).click();
  await page.getByLabel("Sort songs").selectOption("title");
  await page.getByRole("button", { name: "Play Neon Horizon", exact: true }).click();
  await expect(page.getByTestId("player-title")).toHaveText("Neon Horizon");
  await expect(page.getByRole("button", { name: "Pause", exact: true })).toBeVisible();

  // Pause & Resume
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(page.getByRole("button", { name: "Play", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Play", exact: true }).click();
  await expect(page.getByRole("button", { name: "Pause", exact: true })).toBeVisible();

  // Seek forward & verify white timeline progress fill
  const seekSlider = page.getByLabel("Seek playback position");
  await seekSlider.fill("2");
  await seekSlider.dispatchEvent("change");
  await expect(page.getByTestId("player-current-time")).not.toHaveText("0:00");
  await expect(seekSlider).toHaveCSS("background-image", /linear-gradient/);

  // Volume starts at full (100%, unmuted) and can be adjusted
  const volSlider = page.getByLabel("Volume", { exact: true });
  await expect(volSlider).toHaveValue("1");
  await expect(page.getByRole("button", { name: "Mute", exact: true })).toBeVisible();
  await volSlider.fill("0.4");
  await volSlider.dispatchEvent("change");

  // Shuffle toggle
  const shuffleBtn = page.getByRole("button", { name: "Toggle shuffle" });
  await shuffleBtn.click();
  await expect(shuffleBtn).toHaveAttribute("aria-pressed", "true");
  await shuffleBtn.click();

  // Next & Previous (Title A-Z: Neon Horizon -> Ocean Breeze)
  await page.getByRole("button", { name: "Next track" }).click();
  await expect(page.getByTestId("player-title")).toHaveText("Ocean Breeze");
  await page.getByRole("button", { name: "Previous track" }).click();
  await expect(page.getByTestId("player-title")).toHaveText("Neon Horizon");

  // 5. Favorites
  await Promise.all([
    page.waitForResponse((r) => r.url().includes("/api/favorites") && r.ok()),
    page.getByRole("button", { name: "Like Ocean Breeze", exact: true }).click(),
  ]);
  await page.getByRole("button", { name: "Favorites", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Favorites" })).toBeVisible();
  await expect(page.getByText("Ocean Breeze")).toBeVisible();

  // 6. Queue operations
  await page.getByRole("button", { name: "Your Library", exact: true }).click();
  await page.getByRole("button", { name: "Add Ocean Breeze to queue", exact: true }).click();
  await page.getByRole("button", { name: "Toggle playback queue", exact: true }).click();
  const queueDrawer = page.getByRole("complementary", { name: "Playback queue" });
  await expect(queueDrawer).toBeVisible();
  await expect(queueDrawer.getByText("Play Queue (4)")).toBeVisible();
  await expect(queueDrawer.getByText("Ocean Breeze").last()).toBeVisible();
  await page.getByRole("button", { name: "Clear", exact: true }).click();
  await expect(queueDrawer.getByText("Queue is empty")).toBeVisible();
  await page.getByRole("button", { name: "Close queue", exact: true }).click();

  // 7. Playlist creation, add song, remove song
  await page.getByRole("button", { name: "Create playlist", exact: true }).click();
  await page.getByLabel("Playlist Name").fill("Roadtrip Mix");
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Roadtrip Mix" })).toBeVisible();

  await page.getByRole("button", { name: "Your Library", exact: true }).click();
  await page.getByRole("button", { name: "Add Starlight to playlist", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: /Roadtrip Mix/ }).click();

  await page.getByLabel("Primary navigation").getByRole("button", { name: "Roadtrip Mix", exact: true }).click();
  await expect(page.getByText("Starlight")).toBeVisible();
  await page.getByRole("button", { name: "Remove Starlight from playlist", exact: true }).click();
  await expect(page.getByText("This playlist is empty")).toBeVisible();

  // 8. Re-add song, play playlist, and verify Home places recently played playlists above compact recent songs
  await page.getByRole("button", { name: "Your Library", exact: true }).click();
  await page.getByRole("button", { name: "Add Starlight to playlist", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: /Roadtrip Mix/ }).click();
  await page.getByLabel("Primary navigation").getByRole("button", { name: "Roadtrip Mix", exact: true }).click();
  await page.getByRole("button", { name: "Play", exact: true }).click();

  await page.getByLabel("Primary navigation").getByRole("button", { name: "Home", exact: true }).click();
  const playlistsSection = page.getByTestId("home-playlists-section");
  const recentSongsSection = page.getByTestId("home-recent-songs-section");
  const composerSection = page.getByTestId("home-composer-playlists-section");
  await expect(playlistsSection).toBeVisible();
  await expect(recentSongsSection).toBeVisible();
  await expect(composerSection).toBeVisible();
  await expect(playlistsSection.getByText("Roadtrip Mix")).toBeVisible();
  await expect(composerSection.getByText("Unknown Composer")).toBeVisible();

  const plBox = await playlistsSection.boundingBox();
  const rsBox = await recentSongsSection.boundingBox();
  const compBox = await composerSection.boundingBox();
  expect(plBox.y).toBeLessThan(rsBox.y);
  expect(rsBox.y).toBeLessThan(compBox.y);

  const firstRecentRow = recentSongsSection.locator(".song-row:not(.song-row-header)").first();
  await expect(firstRecentRow).toBeVisible();
  await expect(firstRecentRow.locator(".song-thumb")).toBeVisible();

  // 9. Reloading restores the last played song/playlist queue and resume timestamp
  await page.reload();
  await expect(page.getByRole("heading", { name: "Home" })).toBeVisible();
  await expect(page.getByTestId("player-title")).toHaveText("Starlight");
  await page.getByRole("button", { name: "Toggle playback queue", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Playback queue" })).toContainText(
    "From Roadtrip Mix"
  );
  await page.getByRole("button", { name: "Close queue", exact: true }).click();
});

test("mobile viewport layout fits cleanly without horizontal overflow", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill("password123");
  await page.getByRole("button", { name: "Sign In" }).click();
  await expect(page.getByRole("heading", { name: "Home" })).toBeVisible();

  // Mobile nav visible, desktop sidebar collapsed
  const mobileNav = page.getByRole("navigation", { name: "Mobile navigation" });
  await expect(mobileNav).toBeVisible();
  await expect(page.getByLabel("Primary navigation")).toBeHidden();

  await mobileNav.getByRole("button", { name: "Library" }).click();
  await expect(page.getByRole("heading", { name: "Your Library" })).toBeVisible();

  const hasOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth
  );
  expect(hasOverflow).toBe(false);

  // Home playlists appear on top with recently played rows (cover art visible) on mobile too
  await mobileNav.getByRole("button", { name: "Home" }).click();
  const playlistsSection = page.getByTestId("home-playlists-section");
  const recentSongsSection = page.getByTestId("home-recent-songs-section");
  if ((await playlistsSection.count()) > 0 && (await recentSongsSection.count()) > 0) {
    const plBox = await playlistsSection.boundingBox();
    const rsBox = await recentSongsSection.boundingBox();
    expect(plBox.y).toBeLessThan(rsBox.y);
    const firstMobileRow = recentSongsSection.locator(".song-row:not(.song-row-header)").first();
    if ((await firstMobileRow.count()) > 0) {
      await expect(firstMobileRow.locator(".song-thumb")).toBeVisible();
      const thumbBox = await firstMobileRow.locator(".song-thumb").boundingBox();
      expect(thumbBox.width).toBeGreaterThanOrEqual(36);
      const homeOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth > window.innerWidth
      );
      expect(homeOverflow).toBe(false);
    }
  }

  // Open and close mobile Spotify-style fullscreen player when a track is loaded
  const openFullPlayerBtn = page.getByRole("button", { name: /^Open full player for / });
  if ((await openFullPlayerBtn.count()) > 0) {
    await openFullPlayerBtn.click();
    const fullPlayer = page.getByTestId("fullscreen-player");
    await expect(fullPlayer).toBeVisible();
    await expect(fullPlayer.locator(".fullscreen-player-art")).toBeVisible();
    await expect(fullPlayer.getByLabel("Seek playback position")).toBeVisible();
    await fullPlayer.getByRole("button", { name: "Minimize player" }).click();
    await expect(fullPlayer).toHaveCount(0);
  }

  await mobileNav.getByRole("button", { name: "Settings" }).click();
  await expect(page.getByRole("button", { name: /Logout/ })).toBeVisible();

  // Mobile volume popover works cleanly
  await page.getByRole("button", { name: "Volume controls" }).click();
  const mobileVolDialog = page.getByRole("dialog", { name: "Mobile volume" });
  await expect(mobileVolDialog).toBeVisible();
  const mobileVolSlider = page.getByLabel("Mobile volume slider");
  await expect(mobileVolSlider).toHaveValue("1");
  await mobileVolSlider.fill("0.6");
  await mobileVolSlider.dispatchEvent("change");
  await expect(mobileVolDialog.getByText("60%")).toBeVisible();
});
