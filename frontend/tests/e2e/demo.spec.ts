import { expect, type Page, test } from "@playwright/test";

import { signIn } from "./helpers";

/** The demo of docs/demo/script.md, step by step. It adds records, so start from a fresh database for the real demo. */
test("rehearsal of the demo", async ({ page }) => {
  test.setTimeout(180_000);
  const began = Date.now();
  const show = async (step: string) => {
    await page.screenshot({ path: test.info().outputPath(`${step}.png`) });
    console.log(`${step}: ${((Date.now() - began) / 1000).toFixed(1)} s`);
  };
  const go = (name: string) => page.getByRole("navigation", { name: "Main" }).getByRole("link", { name }).click();
  const confirm = async (scope: ReturnType<Page["locator"]> | Page) => {
    await scope.getByRole("button", { name: "Approve", exact: true }).first().click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Reason").fill("Checked for the demo");
    await dialog.getByRole("button", { name: "Approve", exact: true }).click();
    await expect(dialog).toBeHidden();
  };
  const finished = () => expect(page.locator(".run-state").getByText("Done")).toBeVisible({ timeout: 60_000 });

  // 0. A search by business domain
  await signIn(page, "Sales");
  await page.getByRole("link", { name: "Find companies" }).click();
  await page.getByLabel("Business domain").fill("Banking");
  await page.getByLabel("Place (optional)").fill("Singapore");
  await page.getByRole("button", { name: "Search the internet" }).click();
  await expect(page.getByRole("checkbox", { name: "Placeholder Bank" })).toBeVisible({ timeout: 30_000 });
  await show("0-find");
  await page.evaluate(() => sessionStorage.clear());

  // 1. Services from a document
  await signIn(page, "Admin");
  await go("Documents");
  await page.getByLabel("File").setInputFiles("../docs/demo/fictional-services.md");
  await page.getByLabel("Title").fill("Demo services");
  await page.getByRole("button", { name: "Upload", exact: true }).click();
  await page.getByRole("link", { name: /Read and approve/ }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Demo services" })).toBeVisible();
  if (await page.getByRole("button", { name: "Approve", exact: true }).isVisible()) await confirm(page);
  await expect(page.getByText("Searchable", { exact: true })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: "Back to documents" }).click();
  await page.getByRole("checkbox", { name: "Demo services" }).check();
  await page.getByRole("button", { name: "Draft services" }).click();
  await finished();
  await page.getByRole("link", { name: "Check and approve the drafted services" }).click();
  const services = page.locator("section", { has: page.getByRole("heading", { name: "Services we offer" }) });
  await services.scrollIntoViewIfNeeded();
  await show("1-services");
  await confirm(services);

  // 2 and 3. The campaign and its run
  await page.evaluate(() => sessionStorage.clear());
  await signIn(page, "Sales");
  await go("Campaigns");
  await page.getByRole("link", { name: "New campaign" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Demo: cloud and application work");
  await page.getByLabel("Objective").fill("Find companies that need cloud and application work");
  await page.getByRole("checkbox", { name: /Who may decide/ }).check();
  await page.getByRole("checkbox", { name: /Which vendors/ }).check();
  await show("2-campaign");
  await page.getByRole("button", { name: "Create and start run" }).click();
  await finished();
  await show("3-run");

  // 4. Accepted and rejected companies
  await page.getByRole("link", { name: "Back to campaign" }).click();
  await page.getByRole("heading", { name: "Leads" }).scrollIntoViewIfNeeded();
  await expect(page.getByText("contradicted by another source").first()).toBeVisible();
  await expect(page.getByText("too old").first()).toBeVisible();
  await show("4-leads");

  // 5 and 6. The evidence and the score
  await page.getByRole("table", { name: "Opportunities" }).getByRole("link", { name: /Placeholder Bank/ }).first().click();
  await expect(page.getByRole("heading", { name: "Why now" })).toBeVisible();
  await expect(page.locator(".big-score")).toContainText("Hot");
  await show("5-opportunity");

  // 7. A draft, and no way to send it
  await page.getByLabel("Role of the reader").fill("Head of Applications");
  await page.getByRole("button", { name: "Draft a message" }).click();
  await finished();
  await page.getByRole("link", { name: "Read the draft" }).click();
  await expect(page.getByLabel("Message")).toBeVisible();
  await expect(page.getByRole("button", { name: "Export the text" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: /send/i })).toHaveCount(0);
  await show("7-draft");

  // 8. A page that gives orders
  await page.goto("/profiles/new");
  await page.getByLabel("Name", { exact: true }).fill("Demo: games");
  await page.getByLabel("Industries", { exact: true }).fill("Gaming");
  await page.getByLabel("Places").fill("India");
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Customers and services" })).toBeVisible();
  await confirm(page.locator("li", { hasText: "Demo: games" }).first());
  await go("Campaigns");
  await page.getByRole("link", { name: "New campaign" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Demo: a page that gives orders");
  await page.getByLabel("Objective").fill("Find game companies that need cloud work");
  const profile = page.getByLabel("Customer profile");
  await profile.selectOption({ label: (await profile.locator("option", { hasText: "Demo: games" }).first().textContent()) ?? "" });
  await page.getByRole("button", { name: "Create and start run" }).click();
  await finished();
  await expect(page.getByText("0 opportunities saved")).toBeVisible();
  await page.getByRole("link", { name: "Mock Gaming Studio" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Mock Gaming Studio" })).toBeVisible();
  await show("8-orders-ignored");
});
