// Post-deploy smoke (ui-spec §14.3, T8.5 S4): one read-only Chromium project against a deployed site, no webServer.
// `docs.yml` job `post-deploy-smoke` sets BASE_URL=https://dheena18.github.io/pruefstand and EXPECTED_BUILD_ID; locally
// the same spec runs against an assembled site served by scripts/dashboard/serve_under_base.sh (see the spec header).
import { defineConfig, devices } from "@playwright/test";

const ci = process.env["CI"] !== undefined && process.env["CI"] !== "";
const buildIdTimeoutS = Number(process.env["BUILD_ID_TIMEOUT_S"] ?? "600");

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/smoke.deployed.spec.ts",
  outputDir: "test-results-deployed/artifacts",
  // step 0 alone may poll for BUILD_ID_TIMEOUT_S
  timeout: (buildIdTimeoutS + 120) * 1000,
  fullyParallel: false,
  workers: 1,
  retries: 0,
  forbidOnly: ci,
  reporter: [["list"]],
  use: { trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [
    {
      name: "deployed-1280",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1280, height: 900 },
        locale: "de-DE",
        timezoneId: "Europe/Berlin",
        reducedMotion: "reduce",
      },
    },
  ],
});
