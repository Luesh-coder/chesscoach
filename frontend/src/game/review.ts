// A finished game's review: the words for its numbers, and moving between the mistakes.

import type { GameElo, PhaseGrade, ReviewMoment, TacticsGrade } from "../api/events";
import type { Arrow } from "../components/Board";

const WEAKEST = 600; // the ends of the coach's strength scale
const STRONGEST = 2400;

const PLAYED = "rgba(192, 57, 43, 0.8)";
const BETTER = "rgba(74, 138, 58, 0.9)";

/** The move played in red and the better one in green, on the position before them. */
export function momentArrows(moment: ReviewMoment): Arrow[] {
  const arrow = (uci: string, color: string) => ({ from: uci.slice(0, 2), to: uci.slice(2, 4), color });
  return [arrow(moment.played.uci, PLAYED), arrow(moment.best.uci, BETTER)];
}

/** The mistake `by` steps on from `index`, staying on the list. */
export function stepMoment(count: number, index: number, by: 1 | -1): number {
  return Math.min(Math.max(0, index + by), count - 1);
}

/** "900–1400", "under 950", "over 1800"; null when there is no telling. */
export function eloText({ low, high }: GameElo): string | null {
  if (low === null || high === null) return null;
  if (low <= WEAKEST) return `under ${high}`;
  if (high >= STRONGEST) return `over ${low}`;
  return low === high ? String(low) : `${low}–${high}`;
}

const REASONS: Record<NonNullable<PhaseGrade["reason"]>, string> = {
  not_reached: "not reached",
  custom_start: "not from the start",
  no_moves: "no moves",
  too_few_moves: "too few moves",
  too_few_chances: "too few chances",
};

export function gradeNote(grade: PhaseGrade): string {
  return grade.reason ? REASONS[grade.reason] : String(grade.score);
}

/** "3 found, 1 missed, 2 allowed" */
export function tacticsNote({ found, missed, allowed }: TacticsGrade): string {
  return found + missed + allowed ? `${found} found, ${missed} missed, ${allowed} allowed` : "none";
}
