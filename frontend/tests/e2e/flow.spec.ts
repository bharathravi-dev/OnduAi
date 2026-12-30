import { expect, type Page, test } from "@playwright/test";

import { check, signIn } from "./helpers";

/** Find, Reach, Win. The conversation is never closed here, so the test can run again on the same data. */
async function report(page: Page, step: string, fill: () => Promise<void> = async () => {}) {
  const past = page.getByRole("list", { name: "What happened" }).getByRole("listitem");
  await expect(page.getByLabel("What happened?")).toBeVisible();
  const before = await past.count();
  await page.getByLabel("What happened?").selectOption({ label: step });
  await fill();
  const saved = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith("/conversation"));
  await page.getByRole("button", { name: "Save this step" }).click();
  expect((await saved).status()).toBe(201);
  await expect(past).toHaveCount(before + 1); // the form starts again for the next step
}

test("a business domain becomes companies, a conversation and a meeting", async ({ page }) => {
  test.setTimeout(150_000);
  // 1 Find
  await signIn(page, "Admin");
  await page.getByRole("link", { name: "Find companies" }).click();
  await page.getByLabel("Business domain").fill("Banking");
  await page.getByLabel("Place (optional)").fill("Singapore");
  await page.getByLabel("What they may need (optional)").fill("application work");
  await check(page, "find");
  await page.getByRole("button", { name: "Search the internet" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Banking in Singapore" })).toBeVisible();
  const bank = page.getByRole("checkbox", { name: "Placeholder Bank" });
  await expect(bank).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Check 0 companies" })).toBeDisabled();
  await bank.check();
  await check(page, "find-result");
  await page.getByRole("button", { name: "Check 1 company" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Campaign run" })).toBeVisible();
  await expect(page.locator(".run-state").getByText("Done")).toBeVisible({ timeout: 45_000 });
  await page.getByRole("link", { name: "Back to campaign" }).click();
  await page.getByRole("table", { name: "Opportunities" }).getByRole("link", { name: /Placeholder Bank/ }).first().click();

  // 2 Reach
  await expect(page.getByRole("heading", { name: "From lead to meeting" })).toBeVisible();
  const opportunity = page.url();
  await check(page, "opportunity-found");
  await page.getByLabel("Role of the reader").fill("Head of Applications");
  await page.getByRole("button", { name: "Draft a message" }).click();
  await page.getByRole("link", { name: "Read the draft" }).click({ timeout: 30_000 });
  await page.getByRole("button", { name: "Ask for approval" }).click();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Reason").fill("Read it");
  await dialog.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByRole("button", { name: "Export the text" }).click();
  await page.getByRole("link", { name: "report it on the opportunity" }).click();
  await report(page, "I sent the message", () => page.getByLabel("Next step (optional)").fill("Look for a reply on Friday"));
  await expect(page.getByText("Next: Look for a reply on Friday")).toBeVisible();
  await page.goto("/conversations");
  await check(page, "conversations");

  // 3 Win
  await page.goto(opportunity);
  await report(page, "The company replied", () => page.getByLabel("Note (optional)").fill("They plan the work for March"));
  await report(page, "A meeting is booked", () => page.getByLabel("Date and time").fill("2030-01-15T10:30"));
  await expect(page.getByText(/^Meeting: Tue,? 15 Jan 2030/)).toBeVisible();
  const file = page.waitForEvent("download");
  await page.getByRole("button", { name: "Add to my calendar" }).click();
  expect((await file).suggestedFilename()).toBe("meeting.ics");
  await check(page, "opportunity-meeting");
  await page.goto("/meetings");
  await expect(page.getByRole("table", { name: "Meetings" }).getByRole("link", { name: "Placeholder Bank" })).toBeVisible();
  await check(page, "meetings");
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "3 Win" }).last()).toBeVisible();
  await check(page, "overview-flow");
});
