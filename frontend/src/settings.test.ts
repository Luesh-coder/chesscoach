import { afterEach, describe, expect, it, vi } from "vitest";
import { loadSettings, saveSetting } from "./settings";

afterEach(() => vi.unstubAllGlobals());

function storage(entries: Record<string, string> = {}) {
  const data = new Map(Object.entries(entries));
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => data.set(key, value),
  });
}

describe("settings", () => {
  it("are all on at first, and remember what was turned off", () => {
    storage();
    expect(loadSettings()).toEqual({ clickToMove: true, winGraph: true, ratings: true, sounds: true });
    saveSetting("ratings", false);
    expect(loadSettings()).toMatchObject({ ratings: false, winGraph: true });
    saveSetting("ratings", true);
    expect(loadSettings().ratings).toBe(true);
  });

  it("keep the click-to-move choice made before there were other settings", () => {
    storage({ "chesscoach.clickToMove": "off" });
    expect(loadSettings().clickToMove).toBe(false);
  });

  it("fall back to on when storage is blocked", () => {
    const blocked = () => {
      throw new Error("blocked");
    };
    vi.stubGlobal("localStorage", { getItem: blocked, setItem: blocked });
    saveSetting("sounds", false);
    expect(loadSettings().sounds).toBe(true);
  });
});
