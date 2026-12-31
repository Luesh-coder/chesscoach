import { Chess } from "chess.js";
import { afterEach, describe, expect, it, vi } from "vitest";
import { soundFor } from "./sound";

function sound(fen: string, san: string) {
  const move = new Chess(fen).move(san);
  return soundFor(move.before, move.after);
}

describe("soundFor", () => {
  it("has one for a move that is nothing special, castling and promotion included", () => {
    expect(sound(new Chess().fen(), "e4")).toBe("move");
    expect(sound("4k3/8/8/8/8/8/8/R3K3 w Q - 0 1", "O-O-O")).toBe("move");
    expect(sound("8/P7/8/8/8/4k3/8/K7 w - - 0 1", "a8=N")).toBe("move");
  });

  it("knows a capture, en passant included", () => {
    expect(sound("4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1", "exd5")).toBe("capture");
    expect(sound("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "exd6")).toBe("capture");
  });

  it("puts check before capture, and checkmate before both", () => {
    expect(sound("4k3/8/8/8/8/8/8/R3K3 w - - 0 1", "Ra8+")).toBe("check");
    expect(sound("r3k3/8/8/8/8/8/8/R3K3 w - - 0 1", "Rxa8+")).toBe("check");
    expect(sound("r5k1/5ppp/8/8/8/8/8/R3K3 w - - 0 1", "Rxa8#")).toBe("checkmate");
  });
});

describe("playSound", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  /** A browser whose audio takes `ms` to start once the player has clicked. */
  async function browser(ms: number) {
    vi.useFakeTimers({ toFake: ["setTimeout", "performance"] });
    let notes = 0;
    const param = { setValueAtTime() {}, exponentialRampToValueAtTime() {} };
    class SlowAudio {
      state = "suspended";
      currentTime = 0;
      resume = () =>
        new Promise<void>((done) => {
          setTimeout(() => {
            this.state = "running";
            done();
          }, ms);
        });
      createGain = () => ({ gain: param, connect() {} });
      createOscillator = () => {
        notes += 1;
        return { frequency: param, connect: (to: unknown) => to, start() {}, stop() {} };
      };
    }
    vi.stubGlobal("AudioContext", SlowAudio);
    return { ...(await import("./sound")), notes: () => notes };
  }

  it("plays the first move's sound once the audio has started, and only once", async () => {
    const { playSound, unlockSound, notes } = await browser(100);
    unlockSound(); // the press
    unlockSound(); // and its release
    playSound("move");
    expect(notes()).toBe(0);
    await vi.advanceTimersByTimeAsync(100);
    expect(notes()).toBe(2); // the two notes of one tap
    playSound("move");
    expect(notes()).toBe(4);
  });

  it("drops a sound that would come too late for its move", async () => {
    const { playSound, unlockSound, notes } = await browser(1000);
    unlockSound();
    playSound("move");
    await vi.advanceTimersByTimeAsync(1000);
    expect(notes()).toBe(0);
  });
});
