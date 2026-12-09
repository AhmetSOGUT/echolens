import { expect, test } from "@playwright/test";

// The fake backend (backend/tests/e2e_server.py) transcribes both videos as the same talk about
// bread, titled "Scope talk A" and "Scope talk B": either could answer.
const VIDEOS = ["e2eScopeA01", "e2eScopeB01"];
const QUESTION = "Why does sourdough rise slowly?";

test("a question asked within the ticked Sources cites only them, and the conversation keeps them", async ({
  page,
}) => {
  await page.goto("/");
  const url = page.getByLabel("Add a YouTube video or playlist");
  for (const id of VIDEOS) {
    await url.fill(`https://www.youtube.com/watch?v=${id}`);
    await page.getByRole("button", { name: "Add video" }).click();
    await expect(url).toHaveValue(""); // added: the form is ready for the next one
  }
  for (const title of ["Scope talk A", "Scope talk B"]) {
    const source = page.getByRole("listitem").filter({ hasText: title });
    await expect(source.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });
  }

  await page.getByRole("link", { name: "Ask the archive" }).click();
  const sources = page.getByRole("complementary", { name: "Sources to search" });
  await expect(sources).toBeVisible(); // beside the conversation on a desktop screen
  await expect(sources.getByTestId("scope-summary")).toHaveText("Whole archive");
  await sources.getByLabel("Filter sources").fill("scope talk");
  await sources.getByRole("checkbox", { name: /Scope talk B/ }).check();
  await expect(sources.getByTestId("scope-summary")).toHaveText("1 source");

  await page.getByLabel("Question").fill(QUESTION);
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const citations = page.locator("[id^=citation-1-]");
  await expect(citations.first()).toBeVisible();
  for (const citation of await citations.all()) await expect(citation).toContainText("Scope talk B");

  // Reopened, the conversation asks within the same Source.
  await page.reload();
  await expect(page.getByTestId("turn")).toHaveCount(1);
  await expect(sources.getByTestId("scope-summary")).toHaveText("1 source");
  await expect(sources.getByRole("checkbox", { name: /Scope talk B/ })).toBeChecked();

  // Cleared, the whole archive is searched again.
  await sources.getByRole("button", { name: /Clear/ }).click();
  await expect(sources.getByTestId("scope-summary")).toHaveText("Whole archive");
});
