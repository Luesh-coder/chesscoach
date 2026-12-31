// How well each side has played: its moves counted by rating.

import type { Classification, MovePlayed } from "../api/events";

export const CORRECT: ReadonlySet<Classification> = new Set(["brilliant", "best", "good"]);

export interface Performance {
  counts: Record<Classification, number>;
  /** Correct moves as a percentage of the rated ones; null before any is rated. */
  correct: number | null;
  /** Moves whose rating hasn't come yet. They count towards nothing else. */
  pending: number;
}

function summarize(moves: MovePlayed[]): Performance {
  const counts = { brilliant: 0, best: 0, good: 0, inaccuracy: 0, mistake: 0, blunder: 0 };
  let rated = 0;
  let correct = 0;
  for (const { rating } of moves) {
    if (!rating) continue;
    rated += 1;
    counts[rating.classification] += 1;
    if (CORRECT.has(rating.classification)) correct += 1;
  }
  return { counts, correct: rated ? Math.round((100 * correct) / rated) : null, pending: moves.length - rated };
}

/** The player's moves, and the other side's (the coach's, or an imported game's opponent's). */
export function performanceOf(moves: MovePlayed[]): { user: Performance; other: Performance } {
  return {
    user: summarize(moves.filter((move) => move.by === "user")),
    other: summarize(moves.filter((move) => move.by !== "user")),
  };
}
