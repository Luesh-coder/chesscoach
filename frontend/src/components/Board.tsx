import { Chess } from "chess.js";
import { Chessboard } from "react-chessboard";
import type { Side } from "../api/events";

export interface Arrow {
  from: string;
  to: string;
  color?: string;
}

interface Props {
  fen: string;
  orientation: Side;
  arrows?: Arrow[];
  highlights?: string[];
  lastMove?: { from: string; to: string } | null;
  /** Called with a legal move in UCI (promotions are to a queen); return false to refuse. */
  onMove?: (uci: string) => boolean;
}

const ARROW = "rgba(0, 128, 128, 0.75)";

export function Board({ fen, orientation, arrows = [], highlights = [], lastMove, onMove }: Props) {
  const styles: Record<string, Record<string, string>> = {};
  if (lastMove) {
    styles[lastMove.from] = { background: "rgba(255, 214, 0, 0.35)" };
    styles[lastMove.to] = { background: "rgba(255, 214, 0, 0.5)" };
  }
  for (const square of highlights) styles[square] = { background: "rgba(0, 128, 128, 0.35)" };

  function drop(from: string, to: string): boolean {
    if (!onMove) return false;
    const board = new Chess(fen);
    try {
      const move = board.move({ from, to, promotion: "q" });
      return onMove(move.from + move.to + (move.promotion ?? ""));
    } catch {
      return false; // illegal: the piece goes back
    }
  }

  return (
    <div className="board" data-fen={fen}>
      <Chessboard
        id="coach-board"
        position={fen}
        boardOrientation={orientation}
        arePiecesDraggable={Boolean(onMove)}
        onPieceDrop={drop}
        autoPromoteToQueen
        customArrows={arrows.map((a) => [a.from, a.to, a.color ?? ARROW]) as never}
        customSquareStyles={styles}
        animationDuration={250}
      />
    </div>
  );
}
