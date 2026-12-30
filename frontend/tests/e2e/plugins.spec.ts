import { type APIRequestContext, expect, type Page, test } from "@playwright/test";

import { check, signIn } from "./helpers";

const AGENTS = "BMAD-format agents";
const NEWS = "Sample event news";

const plugin = (page: Page, title: string) =>
  page.getByRole("listitem").filter({ has: page.getByRole("heading", { level: 3, name: title }) });

async function turn(page: Page, title: string, action: "Turn on" | "Turn off") {
  const item = plugin(page, title);
  await item.getByRole("button", { name: action }).click();
  await page.getByRole("dialog").getByLabel("Reason").fill("Browser test");
  await page.getByRole("dialog").getByRole("button", { name: action }).click();
  await expect(item.getByText(action === "Turn on" ? "On" : "Off", { exact: true })).toBeVisible();
}

/** The same start for each test, also after one that stopped half way. */
async function allOff({ request }: { request: APIRequestContext }) {
  const signedIn = await request.post("/api/v1/auth/demo", { data: { role: "ADMIN" } });
  const { accessToken } = (await signedIn.json()) as { accessToken: string };
  for (const name of ["bmad-agents", "sample-events"]) {
    const headers = { Authorization: `Bearer ${accessToken}` };
    const reply = await request.post(`/api/v1/plugins/${name}/disable`, { headers, data: { reason: "Browser test" } });
    expect(reply.ok()).toBe(true);
  }
}
test.beforeEach(allOff);
test.afterEach(allOff);

test("An admin turns plugins on, Sales compares both modes, and the admin turns them off", async ({ page }) => {
  await signIn(page, "Admin");
  await page.goto("/settings");
  await expect(plugin(page, "Google Gemini").getByRole("button")).toHaveCount(0);
  await page.getByRole("button", { name: `Test ${NEWS}` }).click();
  await expect(page.getByRole("status", { name: `Test results for ${NEWS}` })).toContainText("The plugin's server answers");
  await turn(page, AGENTS, "Turn on");
  await turn(page, NEWS, "Turn on");
  await check(page, "settings-plugins");

  await page.goto("/campaigns/new");
  await page.getByLabel("Name").fill(`Comparison ${Date.now()}`);
  await page.getByLabel("Objective").fill("Find companies that need cloud work");
  const profile = page.getByLabel("Customer profile");
  await profile.selectOption(await profile.locator("option", { hasText: "Demo ideal customer" }).first().getAttribute("value"));
  await page.getByLabel("Agents", { exact: true }).selectOption({ label: "With BMAD" });
  await check(page, "campaign-new-bmad");
  await page.getByRole("button", { name: "Create and start run" }).click();
  await expect(page.getByText("The run has ended")).toBeVisible({ timeout: 45_000 });
  await expect(page.locator(".run-state")).toContainText("Done");
  await expect(page.getByText("With BMAD (bmad-agents 1.0.0)")).toBeVisible();
  await expect(page.getByText("sample-events 1.0.0")).toBeVisible();
  await check(page, "run-bmad");

  await page.getByRole("link", { name: "Back to campaign" }).click();
  await expect(page.getByRole("button", { name: "Run without BMAD" })).toBeVisible();
  await check(page, "campaign-bmad");
  await page.getByRole("button", { name: "Compare both" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "With and without BMAD" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Results of the two runs" }).getByText("Done")).toHaveCount(2, { timeout: 45_000 });
  await expect(page.getByText(/These are canned sample answers/)).toBeVisible();
  await expect(page.getByText(/Placeholder Bank to move its mobile banking/)).toBeVisible();
  await expect(page.getByText("Not found")).toHaveCount(0);
  await check(page, "comparison");

  await page.goto("/settings");
  await turn(page, NEWS, "Turn off");
  await turn(page, AGENTS, "Turn off");
  await page.goto("/campaigns/new");
  await expect(page.getByText("An admin can turn on the BMAD agents in Settings.")).toBeVisible();
});
