import { expect, test } from "@playwright/test";

test("a conversation is kept: it can be continued after a reload, reopened from the list and deleted", async ({
  page,
}) => {
  page.on("dialog", (dialog) => dialog.accept()); // the delete confirmation
  // A talk about bees, which the fake YouTube titles "Conversation recording".
  await page.goto("/");
  await page.getByLabel("Add a YouTube video").fill("https://www.youtube.com/watch?v=e2eConvo001");
  await page.getByRole("button", { name: "Add video" }).click();
  const source = page.getByRole("listitem").filter({ hasText: "Conversation recording" });
  await expect(source.getByTestId("source-status")).toHaveText("ready", { timeout: 30_000 });

  await page.getByRole("link", { name: "Ask the archive" }).click();
  const question = page.getByLabel("Question");
  const ask = page.getByRole("button", { name: "Ask", exact: true });
  await question.fill("Why do bees dance?");
  await ask.click();
  const turns = page.getByTestId("turn");
  await expect(turns).toHaveCount(1);
  await expect(turns.first().locator("#citation-1-1")).toBeVisible();
  // The first question is searched for as asked, and the answer says which provider wrote it.
  await expect(turns.first()).not.toContainText("Searched for");
  await expect(turns.first()).toContainText("Answered by Groq (fake-model)");
  // The conversation is stored, and named in the URL.
  await expect(page).toHaveURL(/\/ask\?c=[0-9a-f-]{36}$/);
  const firstUrl = page.url();

  // A follow-up: the fake LLM rewrites it with the stored question, and that is shown.
  await question.fill("Who said that?");
  await ask.click();
  await expect(turns).toHaveCount(2);
  await expect(turns.nth(1)).toContainText("Searched for: Who said that? (Why do bees dance?)");
  await expect(turns.nth(1).locator("#citation-2-1")).toContainText("Bees dance to point the hive at flowers.");

  // It survives a reload.
  await page.reload();
  await expect(turns).toHaveCount(2);
  await expect(turns.nth(0)).toContainText("Why do bees dance?");

  // A new conversation starts empty; the first one is listed, titled with its first question.
  const conversations = page.getByRole("navigation", { name: "Past conversations" });
  await page.getByRole("button", { name: "New conversation" }).click();
  await expect(page).toHaveURL(/\/ask$/);
  await expect(turns).toHaveCount(0);
  await expect(page.getByTestId("ask-empty")).toBeVisible();
  await question.fill("Does honey spoil?");
  await ask.click();
  await expect(turns).toHaveCount(1);
  await expect(turns.first()).not.toContainText("Searched for");
  await expect(page).not.toHaveURL(firstUrl);
  const first = conversations.getByRole("link", { name: "Why do bees dance?" });
  await expect(first).toBeVisible();
  await expect(conversations.getByRole("link", { name: "Does honey spoil?" })).toHaveAttribute(
    "aria-current",
    "page",
  );

  // Reopened, the first conversation is continued where it was left.
  await first.click();
  await expect(page).toHaveURL(firstUrl);
  await expect(turns).toHaveCount(2);
  await question.fill("Where do they point?");
  await ask.click();
  await expect(turns).toHaveCount(3);
  await expect(turns.nth(2)).toContainText("Searched for: Where do they point? (Who said that?)");

  // Deleted, it leaves the list, and a new conversation takes its place.
  await conversations.getByRole("button", { name: "Delete the conversation Why do bees dance?" }).click();
  await expect(first).toHaveCount(0);
  await expect(page).toHaveURL(/\/ask$/);
  await expect(turns).toHaveCount(0);
  await page.goto(firstUrl);
  await expect(page.getByText("Conversation not found.")).toBeVisible();
});
