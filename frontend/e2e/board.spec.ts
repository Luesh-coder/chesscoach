import { expect, test, type Page } from "@playwright/test";

// Board.tsx's animationDuration, plus a margin.
const BOARD_SETTLE_MS = 400;

// After a8 the coach's only legal move is Kh6, which it plays at once, with no engine search:
// its reply lands while the board may still be sliding the promoted piece.
const PROMOTE = "8/P4K1k/8/8/8/8/1P6/8 w - - 0 1";

async function startFrom(page: Page, fen: string, color: "White" | "Black" = "White") {
  const me = page.waitForResponse((response) => new URL(response.url()).pathname.endsWith("/me"));
  await page.goto("/");
  await me;
  await page.getByLabel(color, { exact: true }).check();
  await page.getByLabel("A position (FEN)").check();
  await page.getByTestId("start-text").fill(fen);
  await page.getByTestId("start-button").click();
  await page.locator('[data-square="a1"]').waitFor();
  await page.waitForTimeout(BOARD_SETTLE_MS);
}

const square = (name: string) => `[data-square="${name}"]`;

test("a move after a promotion is played, not stuck as a premove", async ({ page }) => {
  await startFrom(page, PROMOTE);
  await page.dragAndDrop(square("a7"), square("a8"));
  await page.getByRole("button", { name: "Queen" }).click();
  await expect(page.getByTestId("move-2")).toContainText("Kh6", { timeout: 30_000 });
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.dragAndDrop(square("b2"), square("b3"));
  await expect(page.getByTestId("move-3")).toContainText("b3", { timeout: 10_000 });
});

const board = (page: Page) => page.locator(".board");

// Hold back the coach's reply (and the confirmation of the player's move with it).
async function slowCoach(page: Page, ms: number) {
  await page.route("**/messages", async (route) => {
    const response = await route.fetch();
    await new Promise((resolve) => setTimeout(resolve, ms));
    await route.fulfill({ response });
  });
}

// A test may end while a reply is still held back.
test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

for (const way of ["drag", "click"] as const) {
  test(`promote to a chosen piece by ${way}, after cancelling, and premove behind it`, async ({ page }) => {
    await startFrom(page, PROMOTE);
    await slowCoach(page, 1500);
    const promote = async () => {
      if (way === "drag") return page.dragAndDrop(square("a7"), square("a8"));
      await page.click(square("a7"));
      await page.click(square("a8"));
    };

    await promote();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("promotion")).toBeHidden();
    await promote();
    await page.getByTestId("promotion").click({ position: { x: 300, y: 300 } });
    await expect(page.getByTestId("promotion")).toBeHidden();
    await expect(board(page)).toHaveAttribute("data-fen", PROMOTE);

    await promote();
    await page.getByRole("button", { name: "Knight" }).click();
    await expect(page.locator(`${square("a8")} [data-piece="wN"]`)).toBeVisible();

    // The coach is still to move: this is a premove.
    await page.waitForTimeout(BOARD_SETTLE_MS);
    await page.dragAndDrop(square("b2"), square("b3"));
    await expect(page.getByTestId("move-1")).toBeHidden();
    await expect(page.getByTestId("move-1")).toContainText("a8=N", { timeout: 30_000 });
    await expect(page.getByTestId("move-3")).toContainText("b3", { timeout: 30_000 });
  });
}

test("a premoved promotion asks for the piece when its turn comes", async ({ page }) => {
  await startFrom(page, PROMOTE);
  await slowCoach(page, 1500);
  await page.dragAndDrop(square("b2"), square("b3"));
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.dragAndDrop(square("a7"), square("a8"));
  await expect(page.getByTestId("promotion")).toBeHidden();
  await expect(page.getByTestId("move-2")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Rook" }).click();
  await expect(page.getByTestId("move-3")).toContainText("a8=R", { timeout: 30_000 });
});

test("a premove kept behind a promotion is cancelled by a right-click", async ({ page }) => {
  await startFrom(page, PROMOTE);
  await slowCoach(page, 1500);
  await page.dragAndDrop(square("a7"), square("a8"));
  await page.getByRole("button", { name: "Queen" }).click();
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.dragAndDrop(square("b2"), square("b3"));
  await page.click(square("d4"), { button: "right" });
  await expect(page.getByTestId("move-2")).toContainText("Kh6", { timeout: 30_000 });
  await page.waitForTimeout(3 * BOARD_SETTLE_MS);
  await expect(board(page)).toHaveAttribute("data-fen", /1P6\/8 w/);
});

test("Black promotes at the bottom of the file, on Black's side of the board", async ({ page }) => {
  await startFrom(page, "8/1p6/8/8/8/8/p4k1K/8 b - - 0 1", "Black");
  await page.dragAndDrop(square("a2"), square("a1"));
  const queen = (await page.getByRole("button", { name: "Queen" }).boundingBox())!;
  const target = (await page.locator(square("a1")).boundingBox())!;
  expect(Math.abs(queen.x - target.x)).toBeLessThan(3);
  expect(Math.abs(queen.y - target.y)).toBeLessThan(3);
  await page.getByRole("button", { name: "Rook" }).click();
  await expect(page.locator(`${square("a1")} [data-piece="bR"]`)).toBeVisible();
});

test("holding a piece shows its moves; click to move can be turned off", async ({ page }) => {
  await startFrom(page, "4k3/8/8/8/8/5p2/8/4K1N1 w - - 0 1");
  await page.hover(square("g1"));
  await page.mouse.down();
  await expect(board(page)).toHaveAttribute("data-targets", "e2 f3 h3");
  await page.mouse.move(5, 5, { steps: 5 }); // drag it off the board: still held
  await expect(board(page)).toHaveAttribute("data-targets", "e2 f3 h3");
  await page.mouse.up();
  await expect(board(page)).toHaveAttribute("data-targets", "");

  // A click keeps the moves up; a click elsewhere, or on the piece again, puts it down.
  for (const elsewhere of ["a5", "g1"]) {
    await page.click(square("g1"));
    await expect(board(page)).toHaveAttribute("data-targets", "e2 f3 h3");
    await page.click(square(elsewhere));
    await expect(board(page)).toHaveAttribute("data-targets", "");
  }

  const toggle = page.getByLabel("Click to move");
  await toggle.uncheck();
  await page.reload();
  await expect(toggle).not.toBeChecked();
  await page.locator(square("g1")).waitFor();
  await page.waitForTimeout(BOARD_SETTLE_MS);
  await page.click(square("g1"));
  await expect(board(page)).toHaveAttribute("data-targets", "");
  await page.click(square("f3"));
  await expect(page.locator(`${square("g1")} [data-piece="wN"]`)).toBeVisible();

  await toggle.check();
  await page.click(square("g1"));
  await page.click(square("f3"));
  await expect(page.getByTestId("move-1")).toContainText("Nxf3", { timeout: 30_000 });
});

test("marks toggle and clear, and leave a drawn arrow alone", async ({ page }) => {
  await startFrom(page, PROMOTE);
  const arrows = page.locator(".board svg path[marker-end], .board svg line[marker-end]");
  await page.hover(square("c3"));
  await page.mouse.down({ button: "right" });
  await page.hover(square("e5"));
  await page.mouse.up({ button: "right" });
  await expect(arrows).toHaveCount(1);
  await page.click(square("d4"), { button: "right" });
  await page.click(square("g2"), { button: "right" });
  await expect(board(page)).toHaveAttribute("data-marks", "d4 g2");
  await page.click(square("d4"), { button: "right" });
  await expect(board(page)).toHaveAttribute("data-marks", "g2");
  await expect(arrows).toHaveCount(1);
  await page.click(square("c6"));
  await expect(board(page)).toHaveAttribute("data-marks", "");
  await expect(arrows).toHaveCount(0);
});

test("a king in check is shown, the player's and the coach's", async ({ page }) => {
  await startFrom(page, "r3k3/8/8/8/8/8/7R/r3K3 w - - 0 1");
  await expect(board(page)).toHaveAttribute("data-check", "e1");
  await page.dragAndDrop(square("e1"), square("e2"));
  await expect(board(page)).not.toHaveAttribute("data-check", "e1");
  await startFrom(page, "4k3/8/8/8/8/8/7R/4K3 w - - 0 1");
  await slowCoach(page, 1500);
  await page.dragAndDrop(square("h2"), square("h8"));
  await expect(board(page)).toHaveAttribute("data-check", "e8");
});

test("step back and forward through the game by button and key", async ({ page }) => {
  await startFrom(page, PROMOTE);
  const back = page.getByRole("button", { name: "Previous move" });
  const forward = page.getByRole("button", { name: "Next move" });
  await expect(back).toBeDisabled();
  await page.dragAndDrop(square("a7"), square("a8"));
  await page.getByRole("button", { name: "Queen" }).click();
  await expect(page.getByTestId("move-2")).toContainText("Kh6", { timeout: 30_000 });
  await expect(forward).toBeDisabled();

  await back.click();
  await expect(page.getByTestId("asking-about")).toContainText("1. a8=Q");
  await page.keyboard.press("ArrowLeft");
  await expect(page.getByTestId("asking-about")).toContainText("the starting position");
  await expect(back).toBeDisabled();
  await page.getByTestId("ask-input").fill("hm");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("asking-about")).toContainText("the starting position");
  await forward.click();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByTestId("asking-about")).toBeHidden();
  await expect(forward).toBeDisabled();
});
