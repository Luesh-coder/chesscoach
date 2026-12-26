// What each side has taken, worked out from the positions around each move.

import type { PieceSymbol } from "chess.js";
import type { Side } from "../api/events";
import { PIECES } from "../board/pieces";
import { sideToMove } from "./state";

export interface Played {
  fen_before: string;
  fen_after: string;
}

// By value, bishops before knights.
const ORDER: PieceSymbol[] = ["q", "r", "b", "n", "p"];

/** How many of each piece `side` has in a position. */
function count(fen: string, side: Side): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const letter of fen.split(" ")[0]!) {
    const piece = letter.toLowerCase();
    if (!(piece in PIECES) || (letter === piece) !== (side === "black")) continue;
    counts[piece] = (counts[piece] ?? 0) + 1;
  }
  return counts;
}

/** The piece a move took, or null. Only the side that didn't move can lose one. */
export function captured(move: Played): PieceSymbol | null {
  const victim: Side = sideToMove(move.fen_before) === "white" ? "black" : "white";
  const before = count(move.fen_before, victim);
  const after = count(move.fen_after, victim);
  return ORDER.find((piece) => (after[piece] ?? 0) < (before[piece] ?? 0)) ?? null;
}

/** The pieces each side has taken in these moves, the most valuable first. */
export function capturesBySide(moves: Played[]): Record<Side, PieceSymbol[]> {
  const taken: Record<Side, PieceSymbol[]> = { white: [], black: [] };
  for (const move of moves) {
    const piece = captured(move);
    if (piece) taken[sideToMove(move.fen_before)].push(piece);
  }
  const byValue = (a: PieceSymbol, b: PieceSymbol) => ORDER.indexOf(a) - ORDER.indexOf(b);
  taken.white.sort(byValue);
  taken.black.sort(byValue);
  return taken;
}

/** How far ahead `side` is in material on the board, in pawns; negative when behind. */
export function materialLead(fen: string, side: Side): number {
  const total = (of: Side) =>
    Object.entries(count(fen, of)).reduce((sum, [piece, n]) => sum + PIECES[piece as PieceSymbol].value * n, 0);
  return total(side) - total(side === "white" ? "black" : "white");
}
