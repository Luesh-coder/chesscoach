import { expect, test, type Page } from "@playwright/test";
import { Chess } from "chess.js";
import { recordSounds, SOUNDS } from "./helpers";

// Lichess puzzle J7l8B (CC0): the Greek gift, Bxh7+ Kxh7 Ng5+.
const GREEK_GIFT = "r1bq1rk1/pp2nppp/2n1p3/2bpP3/8/2NB1N2/PPP2PPP/R1BQ1RK1 w - - 4 9";

// Board.tsx's animationDuration, plus a margin.
const BOARD_SETTLE_MS = 400;

async function drag(page: Page, from: string, to: string) {
  // react-chessboard ignores a drop, silently, until drag and drop is attached (a render after the
  // pieces are drawn). Off the live board (an earlier position, a quiz) it also ignores one while
  // it animates a new position, which it also does on mount; the live board queues it as a
  // premove instead. The animation leaves nothing in the DOM to wait for, so wait out its length.
  await page.locator(`[data-square="${from}"] [draggable="true"]`).waitFor();
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.dragAndDrop(`[data-square="${from}"]`, `[data-square="${to}"]`);
}

// Open the start form and enter a rating. The form fills in the player's saved rating when /me
// answers, so wait for that first: typing before it lands can run the two values together.
async function startForm(page: Page, rating: string) {
  const me = page.waitForResponse((response) => new URL(response.url()).pathname.endsWith("/me"));
  await page.goto("/");
  await me;
  const input = page.getByTestId("rating-input");
  await input.fill(rating);
  await expect(input).toHaveValue(rating);
}

async function boardFen(page: Page): Promise<string> {
  return (await page.locator(".board").getAttribute("data-fen"))!;
}

test("play the coach, open a brilliant move's deep analysis, quiz, ask, take back", async ({ page }) => {
  const heard = await recordSounds(page);
  await startForm(page, "2000");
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
  // Each step forward and the guess make one sound.
  const oneSound = async () => expect(Object.values(SOUNDS)).toContainEqual(await heard());
  await page.getByTestId("quiz-toggle").check();
  await heard();
  for (let i = 0; i < 12; i++) {
    if (await page.getByTestId("quiz-prompt").isVisible()) break;
    await page.getByTestId("walk-next").click();
    if (!(await page.getByTestId("quiz-prompt").isVisible())) await oneSound();
  }
  if (await page.getByTestId("quiz-prompt").isVisible()) {
    expect(await heard()).toEqual([]); // asking isn't a move
    const board = new Chess(await boardFen(page));
    const guess = board.moves({ verbose: true })[0]!;
    await drag(page, guess.from, guess.to);
    await expect(page.getByTestId("quiz-result")).toBeVisible({ timeout: 30_000 });
    await oneSound();
  } else {
    test.info().annotations.push({ type: "note", description: "no only-move to quiz in this line" });
  }

  // A question gets a (fake) checked answer, laid out as a card: the fake coach gives the
  // engine's first line, as a point with its board and the line to walk through.
  await page.getByRole("button", { name: "Back to the game" }).click();
  await page.getByTestId("ask-input").fill("Why does Bxh7+ work?");
  await page.getByRole("button", { name: "Ask" }).click();
  const reply = page.getByTestId("chat").locator("li.assistant");
  await expect(reply).toHaveCount(1, { timeout: 30_000 });
  await expect(reply.getByTestId("answer-summary")).toBeVisible();
  const point = reply.getByTestId("answer-point").first();

  // The point shows its board (clicked beside its text, which holds a chip and a button).
  await point.click({ position: { x: 6, y: 4 } });
  await expect(point).toHaveClass(/shown/);
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(point).not.toHaveClass(/shown/);

  // "Walk me through it": the coach's line takes over the board, one move at a time.
  await point.getByTestId("walk-line").click();
  await expect(page.getByTestId("line-walk")).toBeVisible();
  await expect(page.getByTestId("line-position")).toHaveText("Before the line");
  const before = await boardFen(page);
  await page.getByTestId("line-next").click();
  await expect(page.getByTestId("line-position")).toContainText("(move 1 of");
  await expect(page.getByTestId("line-note")).not.toBeEmpty();
  expect(await boardFen(page)).not.toBe(before);
  await page.getByRole("button", { name: "Back to the game" }).click();
  await expect(page.getByTestId("line-walk")).toBeHidden();
  await expect(page.getByTestId("move-1")).toBeVisible();

  // Look back at the first move and ask what was better: the answer is about the position it was
  // played from.
  await expect(page.getByTestId("asking-about")).toBeHidden();
  await page.getByTestId("move-1").click();
  await expect(page.getByTestId("asking-about")).toContainText("Bxh7+");
  await page.getByTestId("ask-better").click();
  await expect(reply).toHaveCount(2, { timeout: 30_000 });
  await expect(page.getByTestId("chat-about")).toContainText("Bxh7+");
  await reply.nth(1).getByTestId("answer-point").first().click({ position: { x: 6, y: 4 } });
  expect(await boardFen(page)).toBe(GREEK_GIFT);
  await page.getByRole("button", { name: "Back", exact: true }).click();
  await expect(page.getByTestId("asking-about")).toBeVisible(); // still on the selected move
  await page.getByRole("button", { name: "Ask about now" }).click();
  await expect(page.getByTestId("asking-about")).toBeHidden();

  // Take back: from the start, play a different first move.
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Start" }).click();
  await drag(page, "f3", "g5");
  await expect(page.getByTestId("move-1")).toContainText("Ng5", { timeout: 30_000 });
});

test("the board is free as soon as the coach replies, and an early move isn't lost", async ({ page }) => {
  await startForm(page, "1500");
  await page.getByTestId("start-button").click(); // White, from the start

  await drag(page, "e2", "e4");
  const dropped = Date.now();
  await page.getByTestId("move-2").waitFor({ timeout: 30_000 });
  // An upper bound: Playwright checks less often the longer it waits (here, the pick's 0.3 s
  // shows as about 0.8 s). Before ratings moved to the background, the board stayed locked 2-5 s.
  test.info().annotations.push({ type: "coach_reply_ms", description: String(Date.now() - dropped) });

  // At once, with no wait: the coach's piece is still sliding in. Nf3 is legal whatever Black played.
  await page.dragAndDrop('[data-square="g1"]', '[data-square="f3"]');
  await expect(page.getByTestId("move-3")).toContainText("Nf3", { timeout: 30_000 });

  // Straight after the move: the coach is likely still thinking, so this is a premove, played when
  // its reply lands. Bc4 stays legal: no two Black moves check White or reach c4 or d3.
  await page.dragAndDrop('[data-square="f1"]', '[data-square="c4"]');
  await expect(page.getByTestId("move-5")).toContainText("Bc4", { timeout: 30_000 });

  // The ratings come in behind the moves.
  for (const ply of [1, 2, 3, 4, 5]) {
    await expect(page.getByTestId(`move-${ply}`).locator(".badge.pending")).toHaveCount(0, { timeout: 30_000 });
  }
});
