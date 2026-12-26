// The pieces outside the board: their names, symbols and values.

import type { PieceSymbol } from "chess.js";

// U+FE0E asks for the text form: some systems draw the pawn as an emoji.
export const PIECES: Record<PieceSymbol, { name: string; glyph: string; value: number }> = {
  q: { name: "Queen", glyph: "♛\uFE0E", value: 9 },
  r: { name: "Rook", glyph: "♜\uFE0E", value: 5 },
  b: { name: "Bishop", glyph: "♝\uFE0E", value: 3 },
  n: { name: "Knight", glyph: "♞\uFE0E", value: 3 },
  p: { name: "Pawn", glyph: "♟\uFE0E", value: 1 },
  k: { name: "King", glyph: "♚\uFE0E", value: 0 },
};
