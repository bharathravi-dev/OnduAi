import { expect, type Page, test } from "@playwright/test";

import { check, signIn } from "./helpers";

const pick = (page: Page, name: RegExp) => page.getByRole("radio", { name }).check();

test("An admin sees every provider, saves a key that never comes back, and removes it", async ({ page }) => {
  await signIn(page, "Admin");
  await page.goto("/settings");
  await expect(page.getByRole("radio")).toHaveCount(7);
  await check(page, "settings-model");

  await pick(page, /^Anthropic Claude/);
  await expect(page.getByText(/A Claude Pro or Max plan cannot be used here/)).toBeVisible();
  await check(page, "settings-model-claude");

  await pick(page, /^OpenAI/);
  await expect(page.getByLabel("Model", { exact: true })).toHaveCount(0); // first the key
  await page.getByLabel("API key", { exact: true }).fill("sk-browser-test-not-a-real-key");
  await page.getByRole("button", { name: "Save key" }).click();
  await expect(page.getByRole("radio", { name: /^OpenAI.*Key saved/ })).toBeVisible();
  await expect(page.getByLabel("Replace the API key")).toHaveValue("");
  expect(await page.content()).not.toContain("sk-browser-test");
  await expect(page.getByLabel("Most that one run may cost, in USD")).toBeVisible();
  await check(page, "settings-model-key");
  await page.getByRole("button", { name: "Remove key" }).click();
  await expect(page.getByRole("radio", { name: /^OpenAI.*No key yet/ })).toBeVisible();
});

test("A model that cannot be reached changes nothing, and the sample answers stay", async ({ page }) => {
  await signIn(page, "Admin");
  await page.goto("/settings");
  await pick(page, /^Other local model server/);
  await page.getByLabel("Address", { exact: true }).fill("http://postgres:5432/v1");
  await page.getByLabel("Model", { exact: true }).fill("any");
  await page.getByRole("button", { name: "Test and use" }).click();
  await expect(page.getByRole("alert")).toContainText("A local model can only be at");
  await pick(page, /^Sample answers/);
  await page.getByRole("button", { name: "Use sample answers" }).click();
  await expect(page.getByRole("status", { name: "Result of the test" })).toContainText("New runs use the sample answers");
  await expect(page.getByText("In use: Sample answers")).toBeVisible();
});

test("The agents page says what each agent and each BMAD skill does", async ({ page }) => {
  await signIn(page, "Viewer");
  await page.goto("/agents");
  await expect(page.getByText("Finds companies that fit the approved profile", { exact: false })).toBeVisible();
  await expect(page.getByText("onduai-company-scout")).toBeVisible();
  await expect(page.getByRole("table", { name: "BMAD’s own agents" }).getByText("System Architect")).toBeVisible();
  await check(page, "agents");
});

// Needs a real local model: LOCAL_MODEL=qwen3:8b npx playwright test model --project=desktop
test("A real local model is tested and chosen", async ({ page }) => {
  const model = process.env.LOCAL_MODEL;
  test.skip(!model, "LOCAL_MODEL is not set");
  test.setTimeout(240_000);
  await signIn(page, "Admin");
  await page.goto("/settings");
  await pick(page, /^Local model with Ollama/);
  await expect(page.getByText(`Available: `, { exact: false })).toBeVisible();
  await page.getByLabel("Model", { exact: true }).fill(model ?? "");
  await page.getByRole("button", { name: "Test and use" }).click();
  await expect(page.getByRole("status", { name: "Result of the test" })).toContainText(`New runs use ${model}`, { timeout: 200_000 });
  await expect(page.getByText(`The agents run on ${model}.`)).toBeVisible();
  await check(page, "settings-model-local");
  await pick(page, /^Sample answers/);
  await page.getByRole("button", { name: "Use sample answers" }).click();
  await expect(page.getByText("In use: Sample answers")).toBeVisible();
});
