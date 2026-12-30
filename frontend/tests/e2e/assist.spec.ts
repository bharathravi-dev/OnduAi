import { readFileSync } from "node:fs";

import { expect, type Page, test } from "@playwright/test";

import { check, signIn } from "./helpers";

test.describe.configure({ mode: "serial" });

const go = async (page: Page, name: string) => {
  const menu = page.getByRole("button", { name: "Menu" });
  if (await menu.isVisible()) await menu.click();
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name }).click();
};
const swap = async (page: Page, role: "Sales" | "Admin") => {
  await page.evaluate(() => sessionStorage.clear());
  await signIn(page, role);
};
const confirm = async (page: Page, action: string) => {
  await page.getByRole("button", { name: action, exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Reason").fill("Checked in a browser test");
  await dialog.getByRole("button", { name: action, exact: true }).click();
  await expect(dialog).toBeHidden();
};

test("an admin drafts services from a document and corrects them", async ({ page }) => {
  const title = `Services ${Date.now()}`;
  await signIn(page, "Admin");
  await go(page, "Documents");
  await page.getByLabel("File").setInputFiles({
    name: "services.md",
    mimeType: "text/markdown",
    buffer: Buffer.from(`${readFileSync("../docs/demo/fictional-services.md", "utf8")}\nCopy ${title}.\n`), // the same file is kept once
  });
  await page.getByLabel("Title").fill(title);
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  await page.getByRole("link", { name: `Read and approve “${title}”` }).click();
  await confirm(page, "Approve");
  await expect(page.getByText("Searchable", { exact: true })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: "Back to documents" }).click();
  await page.getByRole("checkbox", { name: title }).check();
  await check(page, "documents-draft-services");
  await page.getByRole("button", { name: "Draft services" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Drafting our services" })).toBeVisible();
  await expect(page.getByText(/“Office hours” names no industry/)).toBeVisible({ timeout: 30_000 });
  await check(page, "services-run");
  await page.getByRole("link", { name: "Check and approve the drafted services" }).click();
  await page.getByText("Check or change Fictional test automation").first().click();
  await page.getByRole("textbox", { name: "What it does" }).first().fill("Checks every change before it goes live.");
  await page.getByRole("button", { name: "Save changes" }).first().click();
  await expect(page.getByText("Saved.")).toBeVisible();
  await check(page, "services-draft");
});

test("sales drafts a customer profile from a goal", async ({ page }) => {
  await signIn(page, "Sales");
  await page.goto("/profiles/new");
  const name = `Banks ${Date.now()}`;
  await page.getByLabel("Name of the draft").fill(name);
  await page.getByLabel("Goal").fill("Banks with more than 1,000 employees that rebuild old applications");
  await check(page, "profile-new");
  await page.getByRole("button", { name: "Draft a profile" }).click();
  await expect(page.getByText("Which countries should the companies be in?")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: "Check and approve the drafted profile" }).click();
  await expect(page.getByRole("heading", { name: new RegExp(name) })).toContainText("Draft");
});

test("a message is drafted, approved by an admin and exported once", async ({ page }) => {
  await signIn(page, "Sales");
  await page.goto("/campaigns/new");
  await page.getByLabel("Name", { exact: true }).fill("With contacts");
  await page.getByLabel("Objective").fill("Find companies that need cloud and application work");
  await page.getByRole("checkbox", { name: /Who may decide/ }).check();
  await page.getByRole("checkbox", { name: /Which vendors/ }).check();
  await check(page, "campaign-new-extras");
  await page.getByRole("button", { name: "Create and start run" }).click();
  await expect(page.locator(".run-state").getByText("Done")).toBeVisible({ timeout: 45_000 });
  await check(page, "run-extras");
  await page.getByRole("link", { name: "Back to campaign" }).click();

  await page.getByRole("table", { name: "Opportunities" }).getByRole("link", { name: /Placeholder Bank/ }).first().click();
  await expect(page.getByText("Role only; no current name")).toBeVisible();
  await expect(page.getByText("Vendor: Invented Hosting Services")).toBeVisible();
  await check(page, "opportunity-extras");
  await page.getByLabel("Role of the reader").fill("Head of Applications");
  await page.getByRole("button", { name: "Draft a message" }).click();
  await page.getByRole("link", { name: "Read the draft" }).click({ timeout: 30_000 });
  await expect(page.getByRole("heading", { level: 1, name: "Draft for Placeholder Bank" })).toBeVisible();
  const message = page.getByLabel("Message");
  await message.fill(`${await message.inputValue()}\nCheck ${Date.now()}`);
  await page.getByRole("button", { name: "Save as a new revision" }).click();
  await page.getByRole("button", { name: "Ask for approval" }).click();
  await expect(page.getByText("An admin has to decide.")).toBeVisible();
  await check(page, "draft-waiting");
  const address = page.url();

  await swap(page, "Admin");
  await go(page, "Drafts to approve");
  await check(page, "drafts");
  await page.goto(address);
  await confirm(page, "Approve");
  await page.getByRole("button", { name: "Export the text" }).click();
  await expect(page.getByText("Exported. Nothing was sent.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Export the text" })).toHaveCount(0);
  await check(page, "draft-exported");
});

test("a company is watched, checked and paused", async ({ page }) => {
  await signIn(page, "Sales");
  await go(page, "Opportunities");
  await page.getByRole("link", { name: /Example Retail/ }).first().click();
  await page.getByRole("link", { name: "Everything recorded about this company" }).click();
  const start = page.getByRole("button", { name: "Watch this company" });
  const watched = page.getByRole("link", { name: "This company is watched" });
  await expect(start.or(watched)).toBeVisible();
  if (await start.isVisible()) await start.click();
  await expect(watched).toBeVisible();
  await check(page, "company-watched");
  await watched.click();
  await expect(page.getByText(/Next check/).first()).toBeVisible({ timeout: 30_000 });
  await check(page, "watching");
  await page.getByRole("button", { name: "Pause watching Example Retail Technologies" }).click();
  await expect(page.getByText("Paused").first()).toBeVisible();
});

test("feedback is looked at without changing anything", async ({ page }) => {
  await signIn(page, "Sales");
  await go(page, "Campaigns");
  await page.getByRole("link", { name: "With contacts" }).first().click();
  await page.getByRole("button", { name: "Look at the feedback" }).click();
  await expect(page.getByText(/At least 20 answers are needed/)).toBeVisible({ timeout: 30_000 });
  await check(page, "feedback");
});
