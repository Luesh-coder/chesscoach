import { Chess } from "chess.js";
import { describe, expect, it } from "vitest";
import type { AnswerLine } from "../api/events";
import { lineBoard, next, prev, stepLabel } from "./line";

function lineFrom(fen: string, sans: string[]): AnswerLine {
  const board = new Chess(fen);
  const steps = sans.map((san, i) => {
    const move = board.move(san);
    return {
      san: move.san,
      uci: move.from + move.to,
      by: i % 2 === 0 ? ("user" as const) : ("coach" as const),
      fen: board.fen(),
      note: i === 0 ? "Takes the centre." : "",
    };
  });
  return { start_fen: fen, steps };
}

const START = new Chess().fen();
const LINE = lineFrom(START, ["e4", "e5", "Nf3"]);

describe("walking through a line", () => {
  it("starts before the first move, with that move as an arrow", () => {
    expect(lineBoard(LINE, 0)).toEqual({ fen: START, lastMove: null, arrows: [{ from: "e2", to: "e4" }] });
  });

  it("shows each move's position with the move marked", () => {
    expect(lineBoard(LINE, 2)).toEqual({ fen: LINE.steps[1]!.fen, lastMove: { from: "e7", to: "e5" }, arrows: [] });
    expect(lineBoard(LINE, 3).lastMove).toEqual({ from: "g1", to: "f3" });
  });

  it("stops at either end", () => {
    expect(prev(LINE, 0)).toBe(0);
    expect(next(LINE, 2)).toBe(3);
    expect(next(LINE, 3)).toBe(3);
    expect(lineBoard(LINE, 9).fen).toBe(LINE.steps[2]!.fen);
  });

  it("numbers the moves as in the game", () => {
    expect([1, 2, 3].map((k) => stepLabel(LINE, k))).toEqual(["1. e4", "1... e5", "2. Nf3"]);
    const black = lineFrom("rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1", ["c5", "Nf3"]);
    expect([1, 2].map((k) => stepLabel(black, k))).toEqual(["1... c5", "2. Nf3"]);
  });
});
