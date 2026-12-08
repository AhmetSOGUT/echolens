import { expect, test } from "@playwright/test";

// No network: this stands in for YouTube's embedded player and shows the second it started at.
const PLAYER_STUB = `<!doctype html><title>Player stub</title><body><script>
  document.body.dataset.start = new URLSearchParams(location.search).get("start");
</script></body>`;

test("clicking a Citation's Timestamp starts the embedded YouTube player at that second", async ({
  page,
}) => {
  await page.route("https://www.youtube-nocookie.com/embed/**", (route) =>
    route.fulfill({ contentType: "text/html", body: PLAYER_STUB }),
  );

  // Add a YouTube video; the fake backend "downloads" and transcribes a search-engines talk.
  await page.goto("/");
  await page.getByLabel("Add a YouTube video").fill("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  await page.getByRole("button", { name: "Add video" }).click();
  // The worker downloads the audio, then the Source takes the video's title and channel.
  const source = page.getByRole("listitem").filter({ hasText: "Search engines, explained" });
  await expect(source.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });
  await expect(source).toContainText("The Search Show");

  // Ask, and see the answer stream in, then its Citation.
  await page.getByRole("link", { name: "Ask the archive" }).click();
  await page.getByLabel("Question").fill("Where does Qdrant keep embeddings?");
  const streamed = page.waitForResponse((r) => new URL(r.url()).pathname === "/ask");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  expect((await streamed).headers()["content-type"]).toContain("text/event-stream");
  const answer = page.getByTestId("answer");
  await expect(answer).toContainText("Qdrant keeps those embeddings in collections.");
  await expect(answer).toContainText("[1]");
  const citation = page.locator("#citation-1-1");
  await expect(citation).toContainText("Qdrant keeps those embeddings in collections.");
  await expect(citation).toContainText("Search engines, explained");
  await expect(citation).toContainText("The Search Show");

  // The cited chunk starts at 2:00; clicking its Timestamp starts the player there.
  await citation.getByRole("button", { name: "Play Search engines, explained from 2:00" }).click();

  const player = page.getByTitle("YouTube player: Search engines, explained");
  await expect(player).toHaveAttribute("src", /\/embed\/dQw4w9WgXcQ\?start=120&/);
  await expect(
    page.frameLocator('iframe[title="YouTube player: Search engines, explained"]').locator("body"),
  ).toHaveAttribute("data-start", "120");
});
