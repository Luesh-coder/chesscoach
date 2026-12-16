// Stepping through a deep analysis: the board position at each step, and the quiz that pauses
// at the mover's only-moves for the player to find them.

import { Chess, type Square } from "chess.js";
import type { QuizResult, WalkStep, Walkthrough } from "../api/events";

export interface WalkView {
  index: number; // 0: before the move; k: after ply k of the line
  quiz: boolean;
  awaiting: number | null; // the line ply the player is asked to find
  results: Record<number, QuizResult>;
}

export function startWalk(quiz: boolean): WalkView {
  return { index: 0, quiz, awaiting: null, results: {} };
}

export interface BoardView {
  fen: string;
  lastMove: { from: Square; to: Square } | null;
}

function squares(uci: string): { from: Square; to: Square } {
  return { from: uci.slice(0, 2) as Square, to: uci.slice(2, 4) as Square };
}

function fenAfter(walk: Walkthrough, ply: number): string {
  const next = walk.line[ply];
  if (next) return next.position.fen;
  const last = walk.line[ply - 1]!;
  const board = new Chess(last.position.fen);
  board.move({ ...squares(last.uci), promotion: last.uci[4] });
  return board.fen();
}

export function boardAt(walk: Walkthrough, view: WalkView): BoardView {
  const shown = view.awaiting !== null ? view.awaiting - 1 : view.index;
  if (shown === 0) return { fen: walk.position.fen, lastMove: null };
  return { fen: fenAfter(walk, shown), lastMove: squares(walk.line[shown - 1]!.uci) };
}

export function next(walk: Walkthrough, view: WalkView): WalkView {
  if (view.awaiting !== null) return view; // answer (or reveal) first
  const target = view.index + 1;
  if (target > walk.line.length) return view;
  if (view.quiz && walk.quiz_plies.includes(target) && !view.results[target]) {
    return { ...view, awaiting: target };
  }
  return { ...view, index: target };
}

export function prev(view: WalkView): WalkView {
  if (view.awaiting !== null) return { ...view, awaiting: null };
  return { ...view, index: Math.max(0, view.index - 1) };
}

export function goTo(walk: Walkthrough, view: WalkView, index: number): WalkView {
  return { ...view, awaiting: null, index: Math.min(Math.max(0, index), walk.line.length) };
}

export function answered(view: WalkView, result: QuizResult): WalkView {
  return {
    ...view,
    results: { ...view.results, [result.line_ply]: result },
    awaiting: null,
    index: result.line_ply,
  };
}

export function reveal(view: WalkView): WalkView {
  return view.awaiting === null ? view : { ...view, index: view.awaiting, awaiting: null };
}

export function setQuiz(view: WalkView, quiz: boolean): WalkView {
  return { ...view, quiz, awaiting: quiz ? view.awaiting : null };
}

/** The narrated step for the current ply, if this ply has one. */
export function currentStep(walk: Walkthrough, view: WalkView): WalkStep | undefined {
  return walk.steps.find((step) => step.ply === view.index);
}

export interface ChartPoint {
  ply: number;
  pct: number; // the mover's win%
  material: number; // the mover's balance relative to before the move
}

export function chartPoints(walk: Walkthrough): ChartPoint[] {
  return [
    { ply: 0, pct: walk.verdict.mover_win_pct_before, material: 0 },
    ...walk.line.map((p) => ({ ply: p.ply, pct: p.mover_win_pct, material: p.material })),
  ];
}
