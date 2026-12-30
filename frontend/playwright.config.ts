import { defineConfig, devices } from "@playwright/test";

// The app must be running first (`make up`). CHROME_PATH uses a Chrome that is already installed.
const launchOptions = process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {};

const desktop = { ...devices["Desktop Chrome"], viewport: { width: 1360, height: 850 } };
const phone = { ...devices["Pixel 7"], colorScheme: "dark" as const };

// Turning a plugin on changes every new run, so those tests go last and one at a time. They leave the plugins off.
export default defineConfig({
  testDir: "tests/e2e",
  timeout: 60_000,
  fullyParallel: true,
  workers: 3,
  use: { baseURL: process.env.BASE_URL ?? "http://127.0.0.1:3000", trace: "retain-on-failure", launchOptions },
  // The rehearsal is not a test of the app, so it runs only when asked for: `make rehearse`.
  projects: process.env.DEMO ? [{ name: "demo", testMatch: "demo.spec.ts", use: desktop }] : [
    { name: "desktop", testMatch: "app.spec.ts", use: desktop },
    { name: "phone", testMatch: "app.spec.ts", use: phone },
    { name: "assist-desktop", testMatch: "assist.spec.ts", use: desktop, dependencies: ["desktop", "phone"] },
    { name: "assist-phone", testMatch: "assist.spec.ts", use: phone, dependencies: ["assist-desktop"] },
    { name: "plugins-desktop", testMatch: "plugins.spec.ts", use: desktop, dependencies: ["assist-phone"] },
    { name: "plugins-phone", testMatch: "plugins.spec.ts", use: phone, dependencies: ["plugins-desktop"] },
    { name: "flow-desktop", testMatch: "flow.spec.ts", use: desktop, dependencies: ["plugins-phone"] },
    { name: "flow-phone", testMatch: "flow.spec.ts", use: phone, dependencies: ["flow-desktop"] },
    { name: "model-desktop", testMatch: "model.spec.ts", use: desktop, dependencies: ["flow-phone"], fullyParallel: false },
    { name: "model-phone", testMatch: "model.spec.ts", use: phone, dependencies: ["model-desktop"], fullyParallel: false },
    { name: "upkeep-desktop", testMatch: "upkeep.spec.ts", use: desktop, dependencies: ["model-phone"] },
    { name: "upkeep-phone", testMatch: "upkeep.spec.ts", use: phone, dependencies: ["upkeep-desktop"] },
  ],
});
