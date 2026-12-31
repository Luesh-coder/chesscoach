import { expect, test, type Page } from "@playwright/test";
import { BOARD_SETTLE_MS, recordSounds, SOUNDS, square, startFrom } from "./helpers";

// White's knight can fork king and queen: Nd5+, then Nxb6.
const FORK = "8/4k3/1q6/8/8/2N5/4P3/4K3 w - - 0 1";
const RATED = { timeout: 60_000 };

// Miss the fork, then resign.
async function loseTheFork(page: Page) {
  await startFrom(page, FORK);
  await expect(page.getByRole("button", { name: "Resign" })).toHaveCount(0); // nothing played yet
  await page.dragAndDrop(square("e1"), square("d1"));
  await expect(page.getByTestId("move-2")).toBeVisible(RATED);
  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Resign" }).click();
  await expect(page.getByTestId("review")).toBeVisible(RATED);
}

test("resign, then see the better move, step through it and find it yourself", async ({ page }) => {
  const heard = await recordSounds(page);
  await loseTheFork(page);
  await heard();
  await expect(page.getByRole("button", { name: "Resign" })).toHaveCount(0);
  await expect(page.getByTestId("review-elo")).toContainText("too few moves to tell");
  await expect(page.getByTestId("review-endgame")).toContainText("too few moves");
  await expect(page.getByTestId("opening-name")).toHaveCount(0);

  // The mistake: the position before it, both moves drawn, and why the other was better.
  await page.getByTestId("moment-1").click();
  await expect(page.getByTestId("moment")).toContainText("1. Kd1: blunder");
  await expect(page.getByTestId("moment-note")).toContainText("Nd5+ wins a queen");
  await expect(page.locator(`${square("e1")} [data-piece="wK"]`)).toBeVisible();
  await expect(page.locator(".board svg line, .board svg path[marker-end]")).toHaveCount(2);

  // Its line, and back to the mistake.
  await page.getByRole("button", { name: "Walk me through it" }).click();
  expect(await heard()).toEqual([]);
  await page.getByTestId("line-next").click();
  await expect(page.locator(`${square("d5")} [data-piece="wN"]`)).toBeVisible();
  expect(await heard()).toEqual(SOUNDS.CHECK);
  await page.keyboard.press("ArrowLeft");
  expect(await heard()).toEqual([]);
  await page.getByRole("button", { name: "Back to the mistake" }).click();
  await expect(page.getByTestId("moment-note")).toBeVisible();

  // A second try: a wrong move says so without giving the answer away.
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByTestId("moment-note")).toHaveCount(0);
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.dragAndDrop(square("e1"), square("f1"));
  await expect(page.getByTestId("retry-text")).toContainText("There is better", RATED);
  expect(await heard()).toEqual(SOUNDS.MOVE);
  await expect(page.getByTestId("retry-text")).not.toContainText("Nd5");
  await page.getByRole("button", { name: "Try again" }).click();
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.dragAndDrop(square("c3"), square("d5"));
  await expect(page.getByTestId("retry-text")).toContainText("Nd5+ is the move", RATED);
  expect(await heard()).toEqual(SOUNDS.CHECK);

  await page.getByRole("button", { name: "Back to the review" }).click();
  await expect(page.getByTestId("review")).toBeVisible();
  await expect(page.getByTestId("move-2")).toBeVisible(); // the game itself is unchanged
});

test("playing on from an earlier move takes the review away", async ({ page }) => {
  await loseTheFork(page);
  await page.getByTestId("move-1").click();
  await page.keyboard.press("ArrowLeft");
  await page.waitForTimeout(BOARD_SETTLE_MS);
  page.once("dialog", (dialog) => dialog.accept()); // the later moves will be removed
  await page.dragAndDrop(square("c3"), square("d5"));
  await expect(page.getByTestId("review")).toHaveCount(0, RATED);
  await expect(page.getByTestId("move-1")).toContainText("Nd5+");
  await expect(page.getByRole("button", { name: "Resign" })).toBeVisible();
});

test("an imported game that ended is reviewed, and its summary is written once", async ({ page }) => {
  let written = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/review/summary")) written += 1;
  });
  await page.goto("/");
  await page.getByLabel("A game (PGN)").check();
  await page.getByTestId("start-text").fill("1. f3 e5 2. g4 Qh4#");
  await page.getByTestId("start-button").click();

  await expect(page.getByTestId("review-summary")).toContainText("isn't connected", RATED); // the fake coach
  await expect(page.getByTestId("review-moves")).toContainText("F");
  await expect(page.getByTestId("opening-name")).toContainText("Barnes Opening");
  await expect(page.getByTestId("review")).not.toContainText("The coach was set to");
  expect(written).toBe(1);

  // ← and → go between the mistakes.
  await page.getByTestId("moment-1").click();
  await expect(page.getByTestId("moment-position")).toHaveText("1 of 2");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("moment")).toContainText("2. g4: blunder");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("moment-position")).toHaveText("2 of 2");
  await page.getByRole("button", { name: "What went wrong" }).click();
  await expect(page.getByTestId("line-walk")).toContainText("Before the line");

  await page.reload();
  await expect(page.getByTestId("review-summary")).toContainText("isn't connected", RATED);
  expect(written).toBe(1);
});
