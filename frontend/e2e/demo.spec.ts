import { expect, test, type Page } from "@playwright/test";

// The fake backend (backend/tests/e2e_server.py) titles this video "Demo talk" and reports every
// video as Creative Commons.
const VIDEO_URL = "https://www.youtube.com/watch?v=e2eDemo0001";
const LICENSE = "Creative Commons Attribution license (reuse allowed)";
const EXAMPLE = "Arama yöntemleri hakkında ne söylendi?";

/** Serve the UI as the public demo would: the e2e backend itself stays writable, so the
 * deployment it reports is replaced (its read-only mode is tested at the HTTP API). */
async function asPublicDemo(page: Page) {
  await page.route("**/deployment", (route) =>
    route.fulfill({ json: { read_only: true, example_questions: [EXAMPLE, "What is a vector index?"] } }),
  );
}

test("a cold backend shows the waking-up screen until it is ready", async ({ page }) => {
  let cold = true;
  await page.route("**/deployment", (route) => (cold ? route.abort() : route.fallback()));

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "EchoLens is waking up" })).toBeVisible();

  cold = false;
  await expect(page.getByRole("heading", { name: "Your archive" })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("heading", { name: "EchoLens is waking up" })).toBeHidden();
});

test("each Source is attributed with its license and original link", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Add a YouTube video or playlist").fill(VIDEO_URL);
  await page.getByRole("button", { name: "Add video" }).click();

  const source = page.getByRole("listitem").filter({ hasText: "Demo talk" });
  await expect(source.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });
  await expect(source).toContainText(`License: ${LICENSE}`);
  await expect(source.getByRole("link", { name: /watch/ })).toHaveAttribute("href", VIDEO_URL);

  await source.getByRole("link", { name: "Demo talk" }).click();
  const attribution = page.getByTestId("attribution");
  await expect(attribution).toContainText(LICENSE);
  await expect(attribution.getByRole("link", { name: /YouTube/ })).toHaveAttribute("href", VIDEO_URL);
});

test("the public demo offers no way to change the archive", async ({ page }) => {
  await asPublicDemo(page);
  await page.goto("/");

  await expect(page.getByText("This is a read-only demo")).toBeVisible();
  await expect(page.getByRole("listitem").first()).toBeVisible();
  await expect(page.getByLabel("Add a YouTube video or playlist")).toHaveCount(0);
  await expect(page.getByLabel("Add a recording")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Delete/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Create" })).toHaveCount(0);
});

test("an example question is asked with one click", async ({ page }) => {
  await asPublicDemo(page);
  await page.goto("/ask");

  await page.getByRole("button", { name: EXAMPLE }).click();

  const turn = page.getByTestId("turn");
  await expect(turn.getByRole("heading", { name: EXAMPLE })).toBeVisible();
  // Once the conversation has begun, the suggestions make way for it.
  await expect(page.getByRole("button", { name: EXAMPLE })).toHaveCount(0);
});
