import { expect, test } from "@playwright/test";

import { check, signIn } from "./helpers";

const SEEDED = "Demo ideal customer";

test("Sales creates a campaign, follows the run and reviews an opportunity", async ({ page }) => {
  await signIn(page, "Sales");
  const name = `Browser test ${Date.now()}`;
  await page.getByRole("link", { name: "New campaign" }).click();
  await page.getByLabel("Name").fill(name);
  await page.getByLabel("Objective").fill("Find companies that need cloud work");
  // Another test approves its own profile at the same time, so the seeded one is chosen by name.
  const profile = page.getByLabel("Customer profile");
  await profile.selectOption(await profile.locator("option", { hasText: SEEDED }).first().getAttribute("value"));
  await check(page, "campaign-new");
  await page.getByRole("button", { name: "Create and start run" }).click();

  await expect(page.getByRole("heading", { name: "Campaign run" })).toBeVisible();
  await expect(page.getByText("The run has ended")).toBeVisible({ timeout: 45_000 });
  await expect(page.locator(".run-state")).toContainText("4 opportunities saved");
  await expect(page.getByRole("button", { name: "Cancel run" })).toHaveCount(0);
  await expect(page.locator(".log li").last()).toContainText("finished");
  await check(page, "run");

  await page.getByRole("link", { name: "Back to campaign" }).click();
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
  await expect(page.getByRole("table", { name: "Opportunities" }).getByRole("row")).toHaveCount(5);
  await check(page, "campaign");

  await page.getByRole("table", { name: "Opportunities" }).getByRole("link").first().click();
  await expect(page.getByRole("heading", { name: "Why now" })).toBeVisible();
  await expect(page.getByText("Not known", { exact: true })).toBeVisible();
  await check(page, "opportunity");
  const state = page.getByLabel("Review state");
  const next = (await state.inputValue()) === "WATCHING" ? "REVIEWED" : "WATCHING";
  await state.selectOption(next);
  const saved = page.waitForResponse((r) => r.request().method() === "PATCH");
  await page.getByRole("button", { name: "Save review" }).click();
  // Both browsers may review the same company. The second one is told, not silently overwritten.
  if ((await saved).status() === 409) await expect(page.getByRole("alert")).toContainText("Someone else changed");
  else await expect(page.getByRole("button", { name: "Save review" })).toBeDisabled();
  await page.getByRole("button", { name: "Send feedback" }).click();
  await expect(page.getByText("Feedback saved.")).toBeVisible();
});

test("A lead shows why it was not qualified, and filters stay in the address", async ({ page }) => {
  await signIn(page, "Viewer");
  await page.goto("/leads?status=NEEDS_RESEARCH");
  await expect(page.getByRole("table", { name: "Leads" })).toBeVisible();
  await expect(page.getByText(/^(The event it was found for|No dated event|A confirmed event was found, but)/).first()).toBeVisible();
  await check(page, "leads");
  await page.getByLabel("Company or domain").fill("no such company");
  await expect(page.getByText("No leads match.")).toBeVisible();
  await expect(page).toHaveURL(/search=no\+such\+company/);
  await page.reload();
  await expect(page.getByLabel("Company or domain")).toHaveValue("no such company");
  if (await page.getByRole("button", { name: "Menu" }).isVisible()) await page.getByRole("button", { name: "Menu" }).click();
  await page.getByRole("navigation").getByRole("link", { name: "Leads" }).click();
  await expect(page.getByLabel("Company or domain")).toHaveValue("");
  await expect(page.getByRole("table", { name: "Leads" })).toBeVisible();
  await page.waitForTimeout(500); // longer than the typing pause: the old text must not come back
  expect(new URL(page.url()).search).toBe("");
  await page.goto("/leads?status=QUALIFIED");
  await page.getByRole("table", { name: "Leads" }).getByRole("link").first().click();
  await expect(page.getByRole("heading", { name: "Facts and their sources" })).toBeVisible();
  await check(page, "company");
});

test("A viewer can read but gets no buttons that change things", async ({ page }) => {
  await signIn(page, "Viewer");
  await check(page, "overview");
  await expect(page.getByRole("link", { name: "New campaign" })).toHaveCount(0);
  await page.goto("/opportunities");
  await check(page, "opportunities");
  await page.getByRole("table", { name: "Opportunities" }).getByRole("link").first().click();
  await expect(page.getByText("Your role can read this but not change it.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Save review" })).toHaveCount(0);
  await page.goto("/settings");
  await expect(page.getByText("Only an admin can see the settings.")).toBeVisible();
  await page.goto("/nowhere");
  await expect(page.getByRole("heading", { name: "Page not found" })).toBeVisible();
});

test("An admin uploads, reads, approves and withdraws a document", async ({ page }) => {
  await signIn(page, "Admin");
  await page.goto("/knowledge");
  const title = `Sample ${test.info().project.name} ${Date.now()}`;
  await page.getByLabel("File").setInputFiles({ name: "bad.txt", mimeType: "text/plain", buffer: Buffer.from("") });
  await page.getByLabel("Title").fill(title);
  await page.getByRole("button", { name: "Upload" }).click();
  await expect(page.getByRole("alert")).toContainText("The file is empty");
  const text = `# Cloud\n\n${title} is a fictional service for tests.`;
  await page.getByLabel("File").setInputFiles({ name: "sample.md", mimeType: "text/markdown", buffer: Buffer.from(text) });
  await page.getByRole("button", { name: "Upload" }).click();
  await page.getByRole("link", { name: /^Read and approve/ }).click();
  await expect(page.getByText("is a fictional service for tests.")).toBeVisible();
  await page.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Reason").fill("Fictional sample");
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText("Searchable", { exact: true })).toBeVisible({ timeout: 30_000 });
  await check(page, "document");
  await page.getByRole("button", { name: "Withdraw" }).click();
  await page.getByRole("dialog").getByLabel("Reason").fill("Test is over");
  await page.getByRole("dialog").getByRole("button", { name: "Withdraw" }).click();
  await expect(page.getByText("Test is over")).toBeVisible();
  await expect(page.getByText("Not searchable")).toBeVisible();
  await page.goto("/knowledge");
  await check(page, "documents");
});

test("A customer profile is saved as a draft and approved", async ({ page }) => {
  await signIn(page, "Admin");
  await page.goto("/profiles/new");
  const name = `Profile ${test.info().project.name} ${Date.now()}`;
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel("Industries", { exact: true }).fill("Banking, Retail");
  await page.getByLabel("Fewest people").fill("500");
  await page.getByLabel("Tender").check();
  await check(page, "profile-new");
  await page.getByRole("button", { name: "Save draft" }).click();
  const item = page.getByRole("listitem").filter({ hasText: name });
  await expect(item).toContainText("At least 500 people");
  await item.getByRole("button", { name: "Approve" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Reason").fill("Agreed");
  await dialog.getByRole("button", { name: "Approve" }).click();
  await expect(item).toContainText("Approved");
  await check(page, "profiles");
  for (const path of ["agents", "settings", "campaigns"]) {
    await page.goto(`/${path}`);
    await check(page, path);
  }
});

test("A lost connection during a run is repaired without repeated events", async ({ page }) => {
  await signIn(page, "Sales");
  await page.goto("/campaigns");
  await page.getByRole("table", { name: "Campaigns" }).getByRole("link").first().click();
  const asked: (string | undefined)[] = [];
  await page.route("**/stream", async (route) => {
    asked.push(route.request().headers()["last-event-id"]);
    if (asked.length === 2) return route.abort();
    const whole = await route.fetch();
    const body = await whole.text();
    // The first answer is cut after three events, in the middle of the fourth.
    if (asked.length === 1) return route.fulfill({ response: whole, body: `${body.split("\n\n").slice(0, 3).join("\n\n")}\n\nid: 4\nda` });
    return route.fulfill({ response: whole, body });
  });
  await page.getByRole("button", { name: "Start a run" }).click();
  await expect(page.getByText("The run has ended")).toBeVisible({ timeout: 45_000 });
  await expect(page.locator(".log li").last()).toContainText("The run finished");
  expect(asked.slice(0, 3)).toEqual(["0", "3", "3"]);
  await expect(page.getByText("The run started")).toHaveCount(1);
});

test("The keyboard reaches the content and an expired sign-in returns to the start", async ({ page }) => {
  await signIn(page, "Viewer");
  await page.reload();
  await expect(page.getByRole("heading", { level: 1, name: "Overview" })).toBeVisible();
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("main")).toBeFocused();
  await page.evaluate(() => sessionStorage.setItem("onduai.token", "expired"));
  await page.goto("/leads");
  await expect(page.getByRole("heading", { name: "Choose a demo role" })).toBeVisible();
});
