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

// The pitches each sound starts its notes at (TONES in src/sound.ts).
export const SOUNDS = {
  MOVE: [520, 1900],
  CAPTURE: [320, 1500],
  CHECK: [660, 990],
  CHECKMATE: [784, 622, 523, 392, 262],
};

// Record the sounds' notes instead of playing them, from the next page load on. The function
// returned gives those heard since it was last called.
export async function recordSounds(page: Page): Promise<() => Promise<number[]>> {
  await page.addInitScript(() => {
    const heard: number[] = [];
    const param = (log = false) => ({
      setValueAtTime: (value: number) => log && heard.push(value),
      exponentialRampToValueAtTime: () => {},
    });
    class FakeAudio {
      state = "running";
      currentTime = 0;
      destination = {};
      resume = async () => {};
      createOscillator = () => ({ frequency: param(true), connect: (to: unknown) => to, start() {}, stop() {} });
      createGain = () => ({ gain: param(), connect: (to: unknown) => to });
    }
    Object.assign(window, { AudioContext: FakeAudio, heard });
  });
  return () => page.evaluate(() => (window as unknown as { heard: number[] }).heard.splice(0));
}
