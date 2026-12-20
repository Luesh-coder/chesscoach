// Stepping through an engine line from a coach's answer ("Walk me through it"). Index 0 is the
// position the line starts from; index k is the position after its k-th move.

import type { AnswerLine } from "../api/events";

export interface LineBoard {
  fen: string;
  lastMove: { from: string; to: string } | null;
  arrows: { from: string; to: string }[];
}

function squares(uci: string): { from: string; to: string } {
  return { from: uci.slice(0, 2), to: uci.slice(2, 4) };
}

/** The board at `index`: the start shows the line's first move as an arrow; each later index
 * shows the position after that move, with the move marked. */
export function lineBoard(line: AnswerLine, index: number): LineBoard {
  const at = clamp(line, index);
  if (at === 0) {
    const first = line.steps[0];
    return { fen: line.start_fen, lastMove: null, arrows: first ? [squares(first.uci)] : [] };
  }
  const step = line.steps[at - 1]!;
  return { fen: step.fen, lastMove: squares(step.uci), arrows: [] };
}

export function clamp(line: AnswerLine, index: number): number {
  return Math.min(Math.max(0, index), line.steps.length);
}

export function next(line: AnswerLine, index: number): number {
  return clamp(line, index + 1);
}

export function prev(line: AnswerLine, index: number): number {
  return clamp(line, index - 1);
}

/** "12. Ne2" or "12... Qc7": the k-th move (from 1) numbered as in the game. */
export function stepLabel(line: AnswerLine, k: number): string {
  const [, turn = "w", , , , full = "1"] = line.start_fen.split(" ");
  const ply = (turn === "b" ? 1 : 0) + (k - 1);
  const number = Number(full) + Math.floor(ply / 2);
  const san = line.steps[k - 1]?.san ?? "";
  return ply % 2 === 0 ? `${number}. ${san}` : `${number}... ${san}`;
}
