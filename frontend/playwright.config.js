import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  reporter: "list",
  timeout: 45_000,
  retries: 0,
  use: {
    baseURL: "http://127.0.0.1:18765",
    headless: true,
    viewport: { width: 1280, height: 800 },
  },
  webServer: {
    command: "..\\backend\\.venv\\Scripts\\python.exe ..\\backend\\tests\\e2e_server.py",
    url: "http://127.0.0.1:18765/api/health",
    reuseExistingServer: true,
    timeout: 30_000,
  },
});
