// Choices kept in this browser.

const CLICK_TO_MOVE = "chesscoach.clickToMove";

export function loadClickToMove(): boolean {
  try {
    return localStorage.getItem(CLICK_TO_MOVE) !== "off";
  } catch {
    return true; // storage is blocked: the choice lasts until the page closes
  }
}

export function saveClickToMove(on: boolean): void {
  try {
    localStorage.setItem(CLICK_TO_MOVE, on ? "on" : "off");
  } catch {
    // as above
  }
}
