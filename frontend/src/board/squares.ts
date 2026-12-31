// What the board draws on its squares, and the chess questions behind it. Pure functions.

import { Chess, type Color, type Square } from "chess.js";

export interface Target {
  to: Square;
  capture: boolean;
}

function load(fen: string): Chess | null {
  try {
    return new Chess(fen);
  } catch {
    return null;
  }
}

/** Where the piece on `from` can go; empty if it isn't that side's turn. */
export function legalTargets(fen: string, from: string): Target[] {
  const targets = new Map<Square, Target>(); // a promotion is four moves to one square
  for (const move of load(fen)?.moves({ square: from as Square, verbose: true }) ?? []) {
    targets.set(move.to, { to: move.to, capture: move.captured !== undefined });
  }
  return [...targets.values()];
}

/** The square of the king in check, or null. Only the side to move can be in check. */
export function checkedKing(fen: string): Square | null {
  const board = load(fen);
  if (!board?.inCheck()) return null;
  return board.findPiece({ type: "k", color: board.turn() })[0] ?? null;
}

export function turnOf(fen: string): Color {
  return fen.split(" ")[1] === "b" ? "b" : "w";
}

export type PromotionPiece = "q" | "n" | "r" | "b";

export type Played =
  | { kind: "illegal" }
  | { kind: "promotion" } // legal, once the player has chosen the piece
  | { kind: "move"; uci: string; fen: string };

/** Play `from` to `to`: the move and the position after it. */
export function play(fen: string, from: string, to: string, promotion?: PromotionPiece): Played {
  const board = load(fen);
  const moves = board?.moves({ square: from as Square, verbose: true }).filter((m) => m.to === to) ?? [];
  if (!moves.length) return { kind: "illegal" };
  if (moves[0]!.promotion && !promotion) return { kind: "promotion" };
  const move = moves.find((m) => !m.promotion || m.promotion === promotion);
  if (!move) return { kind: "illegal" };
  return { kind: "move", uci: move.from + move.to + (move.promotion ?? ""), fen: move.after };
}

const fill = (color: string) => `linear-gradient(${color}, ${color})`;

const DOT = "radial-gradient(circle, rgba(20, 30, 30, 0.32) 21%, transparent 23%)";
const RING = "radial-gradient(circle closest-side, transparent 78%, rgba(20, 30, 30, 0.32) 81%)";
const CHECK = "radial-gradient(circle, rgba(255, 0, 0, 0.95) 0%, rgba(231, 0, 0, 0.75) 40%, rgba(169, 0, 0, 0) 90%)";
const MARK = fill("rgba(235, 64, 52, 0.75)");
const HIGHLIGHT = fill("rgba(0, 128, 128, 0.35)");
const SELECTED = fill("rgba(255, 214, 0, 0.5)");
const PREMOVE = fill("rgba(189, 40, 40, 0.8)");

export interface Drawn {
  lastMove?: { from: string; to: string } | null;
  premove?: { from: string; to: string } | null;
  highlights?: string[];
  selected?: string | null;
  marks?: string[];
  check?: string | null;
  targets?: Target[];
}

/** One style per square. Several things can be drawn on a square: each is a background layer,
 * the later ones here on top. */
export function squareStyles(drawn: Drawn): Record<string, { background: string }> {
  const layers = new Map<string, string[]>();
  const add = (square: string | null | undefined, layer: string) => {
    if (square) layers.set(square, [layer, ...(layers.get(square) ?? [])]);
  };
  add(drawn.lastMove?.from, fill("rgba(255, 214, 0, 0.35)"));
  add(drawn.lastMove?.to, fill("rgba(255, 214, 0, 0.5)"));
  add(drawn.premove?.from, PREMOVE);
  add(drawn.premove?.to, PREMOVE);
  for (const square of drawn.highlights ?? []) add(square, HIGHLIGHT);
  add(drawn.selected, SELECTED);
  for (const square of drawn.marks ?? []) add(square, MARK);
  add(drawn.check, CHECK);
  for (const target of drawn.targets ?? []) add(target.to, target.capture ? RING : DOT);
  return Object.fromEntries([...layers].map(([square, all]) => [square, { background: all.join(", ") }]));
}
