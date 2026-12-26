import type { Page } from "@playwright/test";

// Board.tsx's animationDuration, plus a margin.
export const BOARD_SETTLE_MS = 400;

export async function startFrom(page: Page, fen: string, color: "White" | "Black" = "White") {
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

export const square = (name: string) => `[data-square="${name}"]`;

export const board = (page: Page) => page.locator(".board");

// Hold back the coach's reply (and the confirmation of the player's move with it).
export async function slowCoach(page: Page, ms: number) {
  await page.route("**/messages", async (route) => {
    const response = await route.fetch();
    await new Promise((resolve) => setTimeout(resolve, ms));
    await route.fulfill({ response });
  });
}
