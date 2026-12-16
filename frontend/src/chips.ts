// Coach texts write moves as [[move:SAN|pos:N]]; the client shows each as a chip that puts the
// move on the board. Anything that isn't a well-formed tag stays text.

import { Chess, type Square } from "chess.js";

export type Segment = { kind: "text"; text: string } | { kind: "move"; san: string; pos: number };

const TAG = /\[\[move:([^|\]\s]+)\|pos:(\d+)\]\]/g;

export function parseCoachText(text: string): Segment[] {
  const segments: Segment[] = [];
  let last = 0;
  for (const match of text.matchAll(TAG)) {
    const start = match.index ?? 0;
    if (start > last) segments.push({ kind: "text", text: text.slice(last, start) });
    segments.push({ kind: "move", san: match[1]!, pos: Number(match[2]) });
    last = start + match[0].length;
  }
  if (last < text.length) segments.push({ kind: "text", text: text.slice(last) });
  return segments;
}

export interface MovePreview {
  fen: string; // the position the move is played from
  from: Square;
  to: Square;
  san: string;
}

/** The board preview for a chip, or null if the move isn't legal in that position. */
export function previewMove(
  positions: Record<string, string>,
  pos: number,
  san: string,
): MovePreview | null {
  const fen = positions[String(pos)];
  if (!fen) return null;
  try {
    const move = new Chess(fen).move(san);
    return { fen, from: move.from, to: move.to, san: move.san };
  } catch {
    return null;
  }
}
