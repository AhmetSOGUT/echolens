import { expect, test } from "@playwright/test";

test("a follow-up is answered from the conversation, which survives a reload until a new one starts", async ({
  page,
}) => {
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

  // A follow-up: the fake LLM rewrites it with the last question, and that is shown.
  await question.fill("Who said that?");
  await ask.click();
  await expect(turns).toHaveCount(2);
  await expect(turns.nth(1)).toContainText(
    "Searched for: Who said that? (Why do bees dance?)",
  );
  await expect(turns.nth(1).locator("#citation-2-1")).toContainText("Bees dance to point the hive at flowers.");

  // The conversation is kept across a reload.
  await page.reload();
  await expect(turns).toHaveCount(2);
  await expect(turns.nth(0)).toContainText("Why do bees dance?");

  // A new conversation starts empty, and stays empty after a reload.
  await page.getByRole("button", { name: "New conversation" }).click();
  await expect(turns).toHaveCount(0);
  await page.reload();
  await expect(page.getByLabel("Question")).toBeVisible();
  await expect(turns).toHaveCount(0);
});
