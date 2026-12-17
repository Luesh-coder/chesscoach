import { Chess } from "chess.js";
import { useLayoutEffect, useRef } from "react";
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
  /** Called with a legal move in UCI (promotions are to a queen) and the position after it;
   * return false to refuse (the piece goes back). */
  onMove?: (uci: string, fenAfter: string) => boolean;
  /** Let the player queue a move of their own pieces (the `orientation` side) while the other
   * side is to move, or while its move slides in. It is played through `onMove` once the other
   * side has moved, if it is legal then; right-click cancels it. */
  premoves?: boolean;
}

const ARROW = "rgba(0, 128, 128, 0.75)";

export function Board({ fen, orientation, arrows = [], highlights = [], lastMove, onMove, premoves = false }: Props) {
  // react-chessboard plays a premove from a timer set on an earlier render, with that render's
  // drop handler: the handler reads the latest position and onMove from here.
  const latest = useRef({ fen, onMove });
  useLayoutEffect(() => {
    latest.current = { fen, onMove };
  });

  const styles: Record<string, Record<string, string>> = {};
  if (lastMove) {
    styles[lastMove.from] = { background: "rgba(255, 214, 0, 0.35)" };
    styles[lastMove.to] = { background: "rgba(255, 214, 0, 0.5)" };
  }
  for (const square of highlights) styles[square] = { background: "rgba(0, 128, 128, 0.35)" };

  // Two parameters: react-chessboard only calls a drop handler that declares them.
  function drop(from: string, to: string): boolean {
    const { fen, onMove } = latest.current;
    if (!onMove) return false;
    const board = new Chess(fen);
    try {
      const move = board.move({ from, to, promotion: "q" });
      return onMove(move.from + move.to + (move.promotion ?? ""), board.fen());
    } catch {
      return false; // illegal: the piece goes back
    }
  }

  const mine = orientation === "white" ? "w" : "b";

  return (
    <div className="board" data-fen={fen}>
      <Chessboard
        id="coach-board"
        // Only the pieces: a position that differs in castling or en passant rights alone (the
        // server's FEN for a move shown ahead of it) mustn't count as a new position, which
        // react-chessboard animates and ignores drops during.
        position={fen.split(" ")[0]}
        boardOrientation={orientation}
        arePiecesDraggable={Boolean(onMove)}
        isDraggablePiece={({ piece }) => !premoves || piece[0] === mine}
        arePremovesAllowed={premoves}
        onPieceDrop={drop}
        autoPromoteToQueen
        customArrows={arrows.map((a) => [a.from, a.to, a.color ?? ARROW]) as never}
        customSquareStyles={styles}
        animationDuration={250}
      />
    </div>
  );
}
