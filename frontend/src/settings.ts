// The player's on/off choices, kept in this browser. All are on until turned off.

export interface Settings {
  clickToMove: boolean;
  winGraph: boolean;
  ratings: boolean;
  sounds: boolean;
}

export const SETTING_LABELS: Record<keyof Settings, string> = {
  clickToMove: "Click to move",
  winGraph: "Show win% graph",
  ratings: "Show move ratings",
  sounds: "Sounds",
};

const storageKey = (name: keyof Settings) => `chesscoach.${name}`;

function load(name: keyof Settings): boolean {
  try {
    return localStorage.getItem(storageKey(name)) !== "off";
  } catch {
    return true; // storage is blocked: a choice lasts until the page closes
  }
}

export function loadSettings(): Settings {
  return {
    clickToMove: load("clickToMove"),
    winGraph: load("winGraph"),
    ratings: load("ratings"),
    sounds: load("sounds"),
  };
}

export function saveSetting(name: keyof Settings, on: boolean): void {
  try {
    localStorage.setItem(storageKey(name), on ? "on" : "off");
  } catch {
    // as above
  }
}
