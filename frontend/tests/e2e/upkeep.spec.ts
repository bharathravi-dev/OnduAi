import { expect, type Page, test } from "@playwright/test";

import { check, signIn } from "./helpers";

test.describe.configure({ mode: "serial" });

const confirm = async (page: Page, action: string) => {
  await page.getByRole("button", { name: action, exact: true }).last().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Reason").fill("Checked in a browser test");
  await dialog.getByRole("button", { name: action, exact: true }).click();
  await expect(dialog).toBeHidden();
};

test("an opportunity is scored again and the earlier score stays", async ({ page }) => {
  await signIn(page, "Admin");
  await page.goto("/profiles");
  await page.getByText("Draft other weights").click();
  await page.getByLabel("Service match, %").fill("20");
  await expect(page.getByText(/It must be 100%/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Save as a draft" })).toBeDisabled();
  await page.getByLabel("Service match, %").fill("40");
  await page.getByLabel("Strength of the event, %").fill("15");
  await page.getByLabel("Fit with the customer profile, %").fill("15");
  await page.getByLabel("Urgency, %").fill("10");
  await page.getByLabel("Contact access, %").fill("10");
  await page.getByLabel("Quality of the evidence, %").fill("10");
  await check(page, "scoring-draft");
  await page.getByRole("button", { name: "Save as a draft" }).click();
  const drafts = page.locator("section", { has: page.getByRole("heading", { name: "Scoring", exact: true }) });
  await expect(drafts.getByRole("button", { name: "Approve", exact: true })).toHaveCount(1);
  await confirm(page, "Approve");
  await expect(drafts.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0);

  await page.goto("/opportunities");
  await page.getByRole("link", { name: /Placeholder Bank/ }).first().click();
  const again = page.locator("section", { has: page.getByRole("heading", { name: "Score again", exact: true }) });
  await expect(again.getByText(/In use now/)).toBeVisible();
  const before = await again.getByRole("listitem").count();
  await again.getByRole("button", { name: "Score again" }).click();
  await expect(again.getByText("Scored again.")).toBeVisible();
  await expect(again.getByRole("listitem")).toHaveCount(before + 1);
  await expect(again.getByRole("listitem").first()).toContainText("In use now");
  await check(page, "opportunity-scored-again");
});

test("notices tell about ended runs and can be marked as read", async ({ page }) => {
  await signIn(page, "Sales");
  await page.goto("/notices");
  await expect(page.getByRole("listitem").filter({ hasText: /run|company|draft/i }).first()).toBeVisible();
  await check(page, "notices");
  const all = page.getByRole("button", { name: "Mark all as read" });
  if (await all.isVisible()) await all.click();
  await expect(all).toHaveCount(0);
  await expect(page.getByRole("main").getByText("New", { exact: true })).toHaveCount(0);
});

test("deleting old data is off, shows what it would delete, and can be turned on and off", async ({ page }) => {
  await signIn(page, "Admin");
  await page.goto("/settings");
  const part = page.locator("section", { has: page.getByRole("heading", { name: "Deleting old data" }) });
  await expect(part.getByText("Off", { exact: true })).toBeVisible();
  await expect(part.getByText("Withdrawn documents")).toBeVisible();
  await part.getByLabel("Days without a change").fill("10");
  await expect(part.getByText("Choose from 30 to 3,650 days.")).toBeVisible();
  await part.getByLabel("Days without a change").fill("365");
  await check(page, "settings-deleting");
  await confirm(page, "Turn on");
  await expect(part.getByText(/Data is deleted after 365 days/)).toBeVisible();
  await confirm(page, "Turn off");
  await expect(part.getByText("Off", { exact: true })).toBeVisible();
});
