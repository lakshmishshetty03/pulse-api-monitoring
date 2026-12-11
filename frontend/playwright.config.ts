import {defineConfig, devices} from "@playwright/test"

const localStack = process.env.PULSE_E2E_LIVE === "1"
export default defineConfig({
  testDir: "./tests",
  use: {
    ...devices["Desktop Chrome"],
    baseURL: localStack ? "http://localhost:8080" : "http://localhost:4173",
    trace: "retain-on-failure",
  },
  workers: 1,
  webServer: localStack ? undefined : {
    command: "npm run dev -- --port 4173 --strictPort",
    env: {VITE_APP_MODE: "replay"},
    url: "http://localhost:4173",
    reuseExistingServer: false,
  },
})
