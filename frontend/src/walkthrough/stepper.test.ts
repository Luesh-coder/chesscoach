import { describe, expect, it } from "vitest";
import type { LinePly, QuizResult, Walkthrough } from "../api/events";
import { answered, boardAt, chartPoints, currentStep, next, prev, reveal, startWalk } from "./stepper";

// The Greek gift: Bxh7+ Kxh7 Ng5+ Kg8.
const FENS = [
  "r1bq1rk1/pp2nppp/2n1p3/2bpP3/8/2NB1N2/PPP2PPP/R1BQ1RK1 w - - 4 9",
  "r1bq1rk1/pp2nppB/2n1p3/2bpP3/8/2N2N2/PPP2PPP/R1BQ1RK1 b - - 0 9",
  "r1bq1r2/pp2nppk/2n1p3/2bpP3/8/2N2N2/PPP2PPP/R1BQ1RK1 w - - 0 10",
  "r1bq1r2/pp2nppk/2n1p3/2bpP1N1/8/2N5/PPP2PPP/R1BQ1RK1 b - - 1 10",
];
const MOVES = [
  ["Bxh7+", "d3h7", "white"],
  ["Kxh7", "g8h7", "black"],
  ["Ng5+", "f3g5", "white"],
  ["Kg8", "h7g8", "black"],
] as const;

const line: LinePly[] = MOVES.map(([move, uci, by], i) => ({
  ply: i + 1,
  move,
  uci,
  by,
  position: { pos: i + 1, fen: FENS[i]!, side_to_move: by },
  mover_win_pct: 80 + i,
  eval: null,
  material: i === 0 ? -3 : -2,
  is_best: true,
  only_move: by === "white" ? true : null,
  alternative: null,
  motifs: [],
}));

const walk = {
  position: line[0]!.position,
  line,
  quiz_plies: [3],
  steps: [{ ply: 1, kinds: ["sacrifice"], template: "t", motifs: [] }],
  verdict: { mover_win_pct_before: 75 },
} as unknown as Walkthrough;

describe("the walkthrough stepper", () => {
  it("steps through the line, showing each position with its move", () => {
    let view = startWalk(false);
    expect(boardAt(walk, view)).toEqual({ fen: FENS[0], lastMove: null });
    view = next(walk, view);
    expect(boardAt(walk, view)).toEqual({ fen: FENS[1], lastMove: { from: "d3", to: "h7" } });
    expect(currentStep(walk, view)?.ply).toBe(1);
    for (let i = 0; i < 5; i++) view = next(walk, view);
    expect(view.index).toBe(4);
    expect(boardAt(walk, view).fen).toMatch(/^r1bq1rk1\/pp2npp1\//); // computed after the last ply
    expect(prev(view).index).toBe(3);
  });

  it("pauses at a quiz ply until the player answers or asks for the answer", () => {
    let view = next(walk, next(walk, startWalk(true)));
    expect(view.index).toBe(2);
    view = next(walk, view);
    expect(view.awaiting).toBe(3);
    expect(boardAt(walk, view).fen).toBe(FENS[2]); // the position to find the move in
    expect(next(walk, view)).toBe(view);

    const result = { line_ply: 3, correct: true } as QuizResult;
    const after = answered(view, result);
    expect([after.index, after.awaiting, after.results[3]]).toEqual([3, null, result]);
    expect(next(walk, prev(after)).index).toBe(3); // answered once is enough
    expect(reveal(view).index).toBe(3);
  });

  it("charts the mover's win% from before the move", () => {
    expect(chartPoints(walk).map((p) => p.pct)).toEqual([75, 80, 81, 82, 83]);
  });
});
