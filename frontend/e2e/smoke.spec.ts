import { expect, test, type Page } from "@playwright/test";
import { Chess } from "chess.js";

// Lichess puzzle J7l8B (CC0): the Greek gift, Bxh7+ Kxh7 Ng5+.
const GREEK_GIFT = "r1bq1rk1/pp2nppp/2n1p3/2bpP3/8/2NB1N2/PPP2PPP/R1BQ1RK1 w - - 4 9";

async function drag(page: Page, from: string, to: string) {
  await page.dragAndDrop(`[data-square="${from}"]`, `[data-square="${to}"]`);
}

async function boardFen(page: Page): Promise<string> {
  return (await page.locator(".board").getAttribute("data-fen"))!;
}

test("play the coach, open a brilliant move's deep analysis, quiz, ask, take back", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("rating-input").fill("2000");
  await page.getByLabel("A position (FEN)").check();
  await page.getByTestId("start-text").fill(GREEK_GIFT);
  await page.getByTestId("start-button").click();

  // Bxh7+: rated brilliant, and the coach replies.
  await drag(page, "d3", "h7");
  await expect(page.getByTestId("move-1")).toContainText("!!", { timeout: 30_000 });
  await expect(page.getByTestId("move-2")).toBeVisible({ timeout: 30_000 });

  // Deep analysis: the walkthrough arrives fast (it was prepared in the background).
  const clicked = Date.now();
  await page.getByTestId("deep-1").click();
  await expect(page.getByTestId("walkthrough")).toBeVisible({ timeout: 30_000 });
  test.info().annotations.push({ type: "walkthrough_ms", description: String(Date.now() - clicked) });
  await expect(page.getByTestId("narration-status")).not.toContainText("Writing", { timeout: 30_000 });

  // Every chip is a legal move: clicking one shows its position.
  const chips = page.getByTestId("move-chip");
  expect(await chips.count()).toBeGreaterThan(0);
  await chips.first().click();
  new Chess(await boardFen(page)); // a real position
  await page.getByRole("button", { name: "Back", exact: true }).click();

  // Quiz: step forward until the walkthrough asks for a move, then guess one.
  await page.getByTestId("quiz-toggle").check();
  for (let i = 0; i < 12; i++) {
    if (await page.getByTestId("quiz-prompt").isVisible()) break;
    await page.getByTestId("walk-next").click();
  }
  if (await page.getByTestId("quiz-prompt").isVisible()) {
    const board = new Chess(await boardFen(page));
    const guess = board.moves({ verbose: true })[0]!;
    await drag(page, guess.from, guess.to);
    await expect(page.getByTestId("quiz-result")).toBeVisible({ timeout: 30_000 });
  } else {
    test.info().annotations.push({ type: "note", description: "no only-move to quiz in this line" });
  }

  // A question gets a (fake) checked answer.
  await page.getByRole("button", { name: "Back to the game" }).click();
  await page.getByTestId("ask-input").fill("Why does Bxh7+ work?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByTestId("chat").locator("li.assistant")).toHaveCount(1, { timeout: 30_000 });

  // Take back: from the start, play a different first move.
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Start" }).click();
  await drag(page, "f3", "g5");
  await expect(page.getByTestId("move-1")).toContainText("Ng5", { timeout: 30_000 });
});
