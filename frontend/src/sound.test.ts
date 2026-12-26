import { Chess } from "chess.js";
import { describe, expect, it } from "vitest";
import { soundFor } from "./sound";

function sound(fen: string, san: string) {
  const move = new Chess(fen).move(san);
  return soundFor(move.before, move.after);
}

describe("soundFor", () => {
  it("is silent for a quiet move", () => {
    expect(sound(new Chess().fen(), "e4")).toBeNull();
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
