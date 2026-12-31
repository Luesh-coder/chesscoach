import { Chess } from "chess.js";
import { describe, expect, it } from "vitest";
import { captured, capturesBySide, materialLead } from "./captures";

/** Play moves from a position; each with the positions around it. */
function played(sans: string[], fen?: string) {
  const board = new Chess(fen);
  return sans.map((san) => {
    const move = board.move(san);
    return { fen_before: move.before, fen_after: move.after };
  });
}

describe("captures", () => {
  it("lists what each side took, the most valuable first", () => {
    const moves = played(["e4", "d5", "exd5", "Qxd5", "Nc3", "Qe5+", "Be2", "Nf6", "d4", "Qxe2+", "Qxe2"]);
    expect(capturesBySide(moves)).toEqual({ white: ["q", "p"], black: ["b", "p"] });
    expect(capturesBySide(moves.slice(0, 3))).toEqual({ white: ["p"], black: [] });
    expect(materialLead(moves.at(-1)!.fen_after, "white")).toBe(6);
    expect(materialLead(moves.at(-1)!.fen_after, "black")).toBe(-6);
  });

  it("sees en passant", () => {
    const [move] = played(["exd6"], "4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1");
    expect(captured(move!)).toBe("p");
  });

  it("doesn't take a promoted pawn for a lost one, and counts the new piece in the lead", () => {
    const [push] = played(["a8=Q"], "1n5k/P7/8/8/8/8/8/K7 w - - 0 1");
    expect(captured(push!)).toBeNull();
    expect(materialLead(push!.fen_after, "white")).toBe(6);
    const [take] = played(["axb8=N"], "1n5k/P7/8/8/8/8/8/K7 w - - 0 1");
    expect(captured(take!)).toBe("n");
  });

  it("starts empty from a position with pieces missing", () => {
    const moves = played(["Ke2"], "3qk3/8/8/8/8/8/8/4K3 w - - 0 1");
    expect(capturesBySide(moves)).toEqual({ white: [], black: [] });
    expect(materialLead(moves[0]!.fen_after, "black")).toBe(9);
  });
});
