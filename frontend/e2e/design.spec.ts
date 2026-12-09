import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// The fake backend (backend/tests/e2e_server.py) transcribes this video as a gardening talk,
// titled "Design talk".
const VIDEO_URL = "https://www.youtube.com/watch?v=e2eDesign01";
const PHONE = { width: 375, height: 812 };
const DESKTOP = { width: 1440, height: 900 };

/** Fails with axe's findings if the page breaks a WCAG 2 A or AA rule (contrast, labels, …). */
async function expectAccessible(page: Page, screen: string) {
  for (const colorScheme of ["light", "dark"] as const) {
    // Reduced motion turns transitions off, so no color is caught halfway to the new scheme.
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    const { violations } = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa"])
      // The embedded YouTube player is YouTube's page, not ours.
      .exclude("iframe")
      .analyze();
    const found = violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(", ")}`);
    expect(found, `${screen} in ${colorScheme} mode`).toEqual([]);
  }
  await page.emulateMedia({ colorScheme: null, reducedMotion: null });
}

/** Fails if the page scrolls sideways, as it would on a phone with a layout too wide for it. */
async function expectNoSidewaysScroll(page: Page) {
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(overflow).toBeLessThanOrEqual(0);
}

test("every screen meets WCAG AA in light and dark mode and fits a phone", async ({ page }) => {
  await page.route("https://www.youtube-nocookie.com/embed/**", (route) =>
    route.fulfill({ contentType: "text/html", body: "<!doctype html><title>Player stub</title>" }),
  );

  await page.goto("/");
  await page.getByLabel("Add a YouTube video or playlist").fill(VIDEO_URL);
  await page.getByRole("button", { name: "Add video" }).click();
  const source = page.getByRole("listitem").filter({ hasText: "Design talk" });
  await expect(source.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });
  await expectAccessible(page, "The library");

  // The Ask view, empty and then with an answer, its Citations and the player.
  await page.getByRole("link", { name: "Ask the archive" }).click();
  await expect(page.getByTestId("ask-empty")).toBeVisible();
  await expectAccessible(page, "The empty Ask view");
  await page.getByLabel("Question").fill("When should tomatoes be watered?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const citation = page.locator("#citation-1-1");
  await expect(citation).toBeVisible();
  await citation.getByRole("button", { name: /^Play / }).click();
  await expect(page.locator("iframe[title^='YouTube player']")).toBeVisible();
  await expectAccessible(page, "An answer");

  // On a desktop screen the conversations and the Sources sit beside the conversation, which
  // keeps a reading width in the middle.
  await page.setViewportSize(DESKTOP);
  await expect(page.getByRole("complementary", { name: "Conversations" })).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Sources to search" })).toBeVisible();
  const answer = await page.getByTestId("answer").boundingBox();
  expect(answer!.x).toBeGreaterThan(288);
  expect(answer!.x + answer!.width).toBeLessThan(DESKTOP.width - 320);

  // On a phone they are drawers, opened from the conversation's bar.
  await page.setViewportSize(PHONE);
  await expectNoSidewaysScroll(page);
  await expect(page.getByRole("complementary", { name: "Conversations" })).toBeHidden();
  await page.getByRole("button", { name: "Conversations", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Conversations" })).toBeVisible();
  await expectAccessible(page, "The conversations drawer");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("complementary", { name: "Conversations" })).toBeHidden();
  await page.setViewportSize({ width: 1280, height: 800 });

  // The transcript, opened from the Citation.
  await citation.getByRole("link", { name: /transcript/i }).click();
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
  // A segment's Timestamp plays the video beside the transcript.
  await page.getByRole("button", { name: "Play from 0:15" }).click();
  await expect(page.locator("iframe[title^='YouTube player']")).toHaveAttribute("src", /start=15&/);
  await expectAccessible(page, "A transcript");
  await page.setViewportSize(PHONE);
  await expectNoSidewaysScroll(page);

  await page.goto("/");
  await expect(source.getByTestId("source-status")).toHaveText("ready");
  await expectNoSidewaysScroll(page);
});

test("a keyboard user can skip the navigation straight to the page's content", async ({ page }) => {
  await page.goto("/ask");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: "Skip to content" });
  await expect(skip).toBeFocused();
  await expect(skip).toBeVisible();
  await page.keyboard.press("Enter");
  await page.keyboard.press("Tab");
  // The first control of the page itself, past the site's navigation.
  await expect(page.locator("main :focus")).toHaveCount(1);
});
