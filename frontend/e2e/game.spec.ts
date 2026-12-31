import { expect, test, type Page } from "@playwright/test";
import { board, BOARD_SETTLE_MS, recordSounds, slowCoach, SOUNDS, square, startFrom } from "./helpers";

const FIRST = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
// Qg7+ leaves the coach one legal move: Kxg7.
const LOSE_QUEEN = "7k/8/8/8/8/8/1P6/K5Q1 w - - 0 1";
const TAKE_ROOK = "4k3/8/8/8/8/8/r7/K2R4 w - - 0 1";
const MATE_IN_1 = "6k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1";

const sessionId = (page: Page) => page.url().split("/").pop()!;
const taken = (page: Page, by: "user" | "other") => page.getByTestId(`taken-by-${by}`);

test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

async function setting(page: Page, label: string, on: boolean) {
  const button = page.getByRole("button", { name: "Settings" });
  await button.click();
  await page.getByLabel(label).setChecked(on);
  await button.click();
}

test("captured pieces follow the position shown", async ({ page }) => {
  await startFrom(page, LOSE_QUEEN);
  await expect(taken(page, "user")).toHaveText("+10"); // a queen and a pawn up from the start
  await page.dragAndDrop(square("g1"), square("g7"));
  await expect(page.getByTestId("move-2")).toContainText("Kxg7", { timeout: 30_000 });
  await expect(taken(page, "other")).toHaveAttribute("data-pieces", "q");
  await expect(taken(page, "user")).toHaveAttribute("data-pieces", "");
  await expect(taken(page, "user")).toHaveText("+1");
  await page.getByRole("button", { name: "Previous move" }).click();
  await expect(taken(page, "other")).toHaveAttribute("data-pieces", "");
  await expect(taken(page, "user")).toHaveText("+10");

  // The player's own capture shows at once, before the server has confirmed it.
  await startFrom(page, TAKE_ROOK);
  await slowCoach(page, 1500);
  await page.dragAndDrop(square("a1"), square("a2"));
  await expect(taken(page, "user")).toHaveAttribute("data-pieces", "r");
  await expect(page.getByTestId("move-1")).toBeHidden();
  await expect(page.getByTestId("move-2")).toBeVisible({ timeout: 30_000 });
  await expect(taken(page, "user")).toHaveAttribute("data-pieces", "r");
});

test("moves, captures, checks and checkmate each make their own sound, once", async ({ page }) => {
  const heard = await recordSounds(page);
  const { MOVE, CAPTURE, CHECK, CHECKMATE } = SOUNDS;

  await startFrom(page, LOSE_QUEEN);
  await page.dragAndDrop(square("g1"), square("g7"));
  await expect(page.getByTestId("move-2")).toContainText("Kxg7", { timeout: 30_000 });
  await page.waitForTimeout(BOARD_SETTLE_MS);
  expect(await heard()).toEqual([...CHECK, ...CAPTURE]); // the player's, then the coach's

  // Stepping back is silent; stepping forward plays the move again.
  await page.keyboard.press("ArrowLeft");
  expect(await heard()).toEqual([]);
  await page.keyboard.press("ArrowRight");
  expect(await heard()).toEqual([...CAPTURE]);
  await page.keyboard.press("ArrowRight"); // nothing to step to
  expect(await heard()).toEqual([]);

  await page.dragAndDrop(square("b2"), square("b3")); // a quiet move, and the coach's
  await expect(page.getByTestId("move-4")).toBeVisible({ timeout: 30_000 });
  expect(await heard()).toEqual([...MOVE, ...MOVE]);

  // Clicking a move is silent, and so is → held down, after its first step.
  await page.getByTestId("move-1").click();
  expect(await heard()).toEqual([]);
  for (let i = 0; i < 3; i++) await page.keyboard.down("ArrowRight");
  await page.keyboard.up("ArrowRight");
  await expect(page.getByRole("button", { name: "Next move" })).toBeDisabled();
  expect(await heard()).toEqual([...CAPTURE]);

  await startFrom(page, MATE_IN_1);
  await page.dragAndDrop(square("a1"), square("a8"));
  await expect(page.getByTestId("move-1")).toContainText("Ra8#", { timeout: 30_000 });
  expect(await heard()).toEqual([...CHECKMATE]);

  await startFrom(page, LOSE_QUEEN);
  await setting(page, "Sounds", false);
  await page.dragAndDrop(square("g1"), square("g7"));
  await expect(page.getByTestId("move-2")).toContainText("Kxg7", { timeout: 30_000 });
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.keyboard.press("ArrowLeft");
  await page.keyboard.press("ArrowRight");
  expect(await heard()).toEqual([]);
});

test("the win% graph and the ratings can be hidden, and stay hidden", async ({ page }) => {
  await startFrom(page, FIRST);
  await page.dragAndDrop(square("e2"), square("e4"));
  await expect(page.locator(".moves .badge:not(.pending)")).toHaveCount(2, { timeout: 30_000 });
  await expect(page.locator(".win-graph")).toBeVisible();

  // The summary can be opened during the game.
  const summary = page.getByTestId("performance");
  await expect(page.getByTestId("performance-correct")).toBeHidden();
  await summary.getByRole("button").click();
  await expect(page.getByTestId("performance-correct")).toContainText("%");

  await setting(page, "Show win% graph", false);
  await setting(page, "Show move ratings", false);
  for (const reload of [false, true]) {
    if (reload) await page.reload();
    await expect(page.getByTestId("move-2")).toBeVisible();
    await expect(page.locator(".win-graph")).toHaveCount(0);
    await expect(page.locator(".badge")).toHaveCount(0);
    await expect(summary).toHaveCount(0);
  }
  await setting(page, "Show move ratings", true);
  await expect(page.locator(".moves .badge:not(.pending)")).toHaveCount(2);
});

for (const ratings of [true, false]) {
  test(`the summary opens at checkmate, with ratings ${ratings ? "shown" : "hidden"}`, async ({ page }) => {
    await startFrom(page, MATE_IN_1);
    if (!ratings) await setting(page, "Show move ratings", false);
    const correct = page.getByTestId("performance-correct");
    await expect(correct).toBeHidden();
    await page.dragAndDrop(square("a1"), square("a8"));
    await expect(correct).toHaveText("Correct moves100%–", { timeout: 30_000 });
    await expect(page.getByTestId("performance-best")).toContainText("Best10");
    await page.getByTestId("performance").getByRole("button").click();
    await expect(correct).toBeHidden();
  });
}

test("leave a game, continue it from the start page, and play on", async ({ page }) => {
  await startFrom(page, FIRST);
  const id = sessionId(page);
  await page.dragAndDrop(square("e2"), square("e4"));
  await expect(page.getByTestId("move-2")).toBeVisible({ timeout: 30_000 });
  await page.getByTestId("ask-input").fill("What now?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByTestId("answer-summary")).toBeVisible({ timeout: 30_000 });
  const reply = await page.getByTestId("move-2").innerText();

  const resume = async () => {
    await page.getByRole("link", { name: "Chesscoach" }).click();
    await expect(page.locator("li", { has: page.getByTestId(`continue-${id}`) })).toContainText("your turn · just now");
    await page.getByTestId(`continue-${id}`).click();
    await expect(page.getByTestId("move-2")).toContainText(reply.trim().split(/\s/)[0]!);
    await expect(page.getByTestId("chat").locator("> li")).toHaveCount(2);
    await page.waitForTimeout(BOARD_SETTLE_MS);
  };
  await resume();
  await page.dragAndDrop(square("g1"), square("f3")); // legal whatever Black played
  await expect(page.getByTestId("move-4")).toBeVisible({ timeout: 30_000 });

  // Again in the same tab: the game as it is now, not as it was when first opened.
  await resume();
  await expect(page.getByTestId("move-4")).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("move-4")).toBeVisible();
});

test("the coach moves on reopening a game left during its turn", async ({ page }) => {
  await page.goto("/");
  // Play a move, and go away as soon as it is saved, before the coach has replied.
  const { id, moves } = await page.evaluate(async () => {
    const post = (path: string, body: unknown, signal?: AbortSignal) =>
      fetch(`/api/coach/sessions${path}`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), signal,
      });
    const { id } = await (await post("", { user_color: "white", opponent_rating: 1500 })).json();
    const leave = new AbortController();
    const response = await post(`/${id}/messages`, { board_event: { type: "move", uci: "e2e4" } }, leave.signal);
    await response.body!.getReader().read();
    leave.abort();
    await new Promise((resolve) => setTimeout(resolve, 1500));
    const state = await (await fetch(`/api/coach/sessions/${id}`)).json();
    return { id, moves: state.game.moves.length };
  });
  test.info().annotations.push({ type: "moves_when_left", description: String(moves) });
  await page.goto(`/#/session/${id}`);
  await expect(page.getByTestId("move-2")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("a coach's move that comes while the game is reopening is picked up", async ({ page }) => {
  await startFrom(page, FIRST);
  const id = sessionId(page);
  await page.dragAndDrop(square("e2"), square("e4"));
  await expect(page.getByTestId("move-2")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("link", { name: "Chesscoach" }).click();

  // The game as it was just before the coach's move was saved.
  let stale = true;
  await page.route(`**/sessions/${id}`, async (route) => {
    if (!stale) return route.fallback();
    stale = false;
    const response = await route.fetch();
    const state = await response.json();
    state.game.moves.pop();
    state.game.to_move = "coach";
    await route.fulfill({ response, json: state });
  });
  await page.getByTestId(`continue-${id}`).click();
  await expect(page.getByTestId("move-2")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("board-status")).toHaveText("Your move");
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(board(page)).toHaveAttribute("data-fen", / w /);
});
