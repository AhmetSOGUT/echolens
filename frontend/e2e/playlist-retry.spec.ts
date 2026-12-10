import { expect, test } from "@playwright/test";

// The fake backend (backend/tests/e2e_server.py) knows one playlist of two talks. The
// "Flaky talk" fails to download the first time.
const PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLe2eSearchTalks";

test("a playlist adds each video, a failed one can be retried, and re-adding adds nothing", async ({
  page,
}) => {
  await page.goto("/");
  // The added-videos note; Next's dev server may show a "Compiling" status of its own.
  const note = page.getByRole("status").filter({ hasText: "Search talks" });
  await page.getByLabel("Add a YouTube video or playlist").fill(PLAYLIST_URL);
  await page.getByRole("button", { name: "Add playlist" }).click();
  await expect(note).toHaveText("Added 2 videos from “Search talks”.");

  const steady = page.getByRole("listitem").filter({ hasText: "Steady talk" });
  await expect(steady.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });
  // Until its download succeeds, the flaky video is titled with its URL.
  const flaky = page.getByRole("listitem").filter({ hasText: "watch?v=e2eFlaky002" });
  await expect(flaky.getByTestId("source-status")).toHaveText("failed", { timeout: 30_000 });
  await expect(flaky).toContainText("The download timed out.");

  await flaky.getByRole("button", { name: /^Retry / }).click();
  const retried = page.getByRole("listitem").filter({ hasText: "Flaky talk" });
  await expect(retried.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });
  await expect(retried.getByRole("button", { name: /^Retry / })).toHaveCount(0);

  await page.getByLabel("Add a YouTube video or playlist").fill(PLAYLIST_URL);
  await page.getByRole("button", { name: "Add playlist" }).click();
  await expect(note).toHaveText(
    "Added 0 videos from “Search talks”. 2 videos already in the archive.",
  );
  // Only this playlist's talks: other tests add to the same archive at the same time.
  await expect(page.getByRole("listitem").filter({ hasText: /Steady talk|Flaky talk/ })).toHaveCount(2);
});
