import { expect, test } from "@playwright/test";

// The fake backend (backend/tests/e2e_server.py) transcribes this video as the search talk,
// titled "Collected talk".
const VIDEO_URL = "https://www.youtube.com/watch?v=e2eCollect1";
const QUESTION = "Where does Qdrant keep embeddings?";

test("a video added into a Collection answers questions scoped to it, and deleting it removes it", async ({
  page,
}) => {
  page.on("dialog", (dialog) => dialog.accept()); // the delete confirmations
  const name = `Talks ${Date.now()}`; // unique, so a retried run doesn't clash with the first

  await page.goto("/");
  await page.getByLabel("New Collection name").fill(name);
  await page.getByRole("button", { name: "Create" }).click();
  const collections = page.locator("section", { has: page.getByRole("heading", { name: "Collections" }) });
  const collection = collections.getByRole("listitem").filter({ hasText: name });
  await expect(collection).toContainText("0 sources");

  await page.getByLabel("Add a YouTube video or playlist").fill(VIDEO_URL);
  await page.locator("#youtube-collection").selectOption({ label: name });
  await page.getByRole("button", { name: "Add video" }).click();
  const source = page.getByRole("listitem").filter({ hasText: "Collected talk" });
  await expect(source.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });
  await expect(source.getByRole("button", { name: `Remove Collected talk from ${name}` })).toBeVisible();
  await expect(collection).toContainText("1 source");

  // Scoped to the Collection, only its video can be cited.
  await page.getByRole("link", { name: "Ask the archive" }).click();
  await page.getByLabel("Tick a Collection's sources").selectOption({ label: name });
  await expect(page.getByRole("checkbox", { name: /Collected talk/ })).toBeChecked();
  await page.getByLabel("Question").fill(QUESTION);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.locator("#citation-1-1")).toContainText("Collected talk");
  await expect(page.locator("[id^=citation-1-]")).toHaveCount(1);

  // Deleted, it is gone from the library and from its Collection.
  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Sources" }).click();
  await page.getByRole("button", { name: "Delete Collected talk" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: "Collected talk" })).toHaveCount(0);
  await expect(collection).toContainText("0 sources");

  await page.getByRole("button", { name: `Delete the Collection ${name}` }).click();
  await expect(collection).toHaveCount(0);
});
