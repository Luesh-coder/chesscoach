import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from "react";
import { Chessboard } from "react-chessboard";
import type { Side } from "../api/events";
import { checkedKing, legalTargets, play, squareStyles, turnOf, type PromotionPiece } from "../board/squares";
import { PromotionPicker } from "./PromotionPicker";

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
  /** Called with a legal move in UCI and the position after it (for a promotion, once the player
   * has chosen the piece); return false to refuse (the piece goes back). */
  onMove?: (uci: string, fenAfter: string) => boolean;
  /** Let the player queue a move of their own pieces (the `orientation` side) while the other
   * side is to move, or while its move slides in. It is played through `onMove` once the other
   * side has moved, if it is legal then; right-click cancels it. */
  premoves?: boolean;
  /** Also move by clicking a piece, then a square it can go to. */
  clickToMove?: boolean;
}

interface FromTo {
  from: string;
  to: string;
}

/** What react-chessboard's ref offers (its types say HTMLDivElement). */
interface BoardHandle {
  clearPremoves: (clearLastPieceColour?: boolean) => void;
}

const ARROW = "rgba(0, 128, 128, 0.75)";
const ANIMATION_MS = 250;
const NO_ARROWS: Arrow[] = [];

export function Board({
  fen,
  orientation,
  arrows = NO_ARROWS,
  highlights,
  lastMove,
  onMove,
  premoves = false,
  clickToMove = false,
}: Props) {
  // Only the pieces: a position that differs in castling or en passant rights alone (the server's
  // FEN for a move shown ahead of it) mustn't count as a new position, which react-chessboard
  // animates and ignores drops during.
  const position = fen.split(" ")[0]!;
  const turn = turnOf(fen);
  const mine = orientation === "white" ? "w" : "b";

  // react-chessboard plays a premove from a timer set on an earlier render, with that render's
  // drop handler: the handler reads the latest position and onMove from here.
  const latest = useRef({ fen, position, onMove });
  useLayoutEffect(() => {
    latest.current = { fen, position, onMove };
  });

  const board = useRef<BoardHandle>(null);
  const [held, setHeld] = useState<string | null>(null); // the piece under a pressed button
  const [selected, setSelected] = useState<string | null>(null); // the piece clicked, to move next
  const [marks, setMarks] = useState<string[]>([]);
  const [promotion, setPromotion] = useState<(FromTo & { position: string }) | null>(null);
  const [premove, setPremove] = useState<FromTo | null>(null);

  useEffect(() => {
    setHeld(null);
    setSelected(null);
    setMarks([]);
  }, [position]);

  /** Play a move, or ask which piece a pawn becomes. False if it isn't played (yet). */
  const attempt = useCallback((from: string, to: string, piece?: PromotionPiece): boolean => {
    const { fen, position, onMove } = latest.current;
    if (!onMove) return false;
    const played = play(fen, from, to, piece);
    if (played.kind === "promotion") setPromotion({ from, to, position });
    return played.kind === "move" && onMove(played.uci, played.fen);
  }, []);

  /** A move react-chessboard didn't drop itself. It remembers which side moved last, to tell
   * premoves from moves, but doesn't update that when a move from outside is followed by another
   * before it has slid in: it would then take every later move for a premove, and never play it.
   * So make it forget first. */
  const attemptOwn = useCallback(
    (from: string, to: string, piece?: PromotionPiece) => {
      board.current?.clearPremoves();
      attempt(from, to, piece);
    },
    [attempt],
  );

  // Two parameters: react-chessboard only calls a drop handler that declares them.
  function drop(from: string, to: string): boolean {
    // Having forgotten who moved last (see attemptOwn), it hands over a premove as a move: keep it.
    if (premoves && turnOf(latest.current.fen) !== mine) {
      setPremove({ from, to });
      return false;
    }
    return attempt(from, to);
  }

  // The player's turn, with the last move slid in and any premove react-chessboard held played
  // (that changes the position, which cancels this): play the one kept here, and make sure
  // react-chessboard takes the next move for a move.
  useEffect(() => {
    if (!premoves || turn !== mine) return;
    const timer = setTimeout(() => {
      board.current?.clearPremoves();
      if (premove) {
        setPremove(null);
        attempt(premove.from, premove.to);
      }
    }, ANIMATION_MS + 50);
    return () => clearTimeout(timer);
  }, [position, turn, mine, premoves, premove, attempt]);

  // Pieces that can move now. While the other side is to move the player's can only premove.
  const canMove = onMove !== undefined && (!premoves || turn === mine);
  const targetsOf = (square: string) => (canMove ? legalTargets(fen, square) : []);
  const active = held ?? (clickToMove ? selected : null);
  const targets = active ? targetsOf(active) : [];
  const check = useMemo(() => checkedKing(fen), [fen]);

  function press(event: PointerEvent) {
    if (event.button !== 0) return;
    const square = (event.target as Element).closest("[data-square]")?.getAttribute("data-square");
    if (!square || (clickToMove && selected && targets.some((t) => t.to === square))) return;
    if (targetsOf(square).length) setHeld(square);
  }

  // A press can end off the board. Starting a drag cancels the mouse's pointer: the piece is
  // still held then, until onPieceDragEnd.
  useEffect(() => {
    if (!held) return;
    const release = () => setHeld(null);
    const cancel = (event: globalThis.PointerEvent) => event.pointerType !== "mouse" && release();
    window.addEventListener("pointerup", release);
    window.addEventListener("pointercancel", cancel);
    return () => {
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", cancel);
    };
  }, [held]);

  function click(square: string) {
    setMarks([]);
    if (!clickToMove) return;
    if (selected && targetsOf(selected).some((t) => t.to === square)) {
      setSelected(null);
      attemptOwn(selected, square);
    } else {
      setSelected(square !== selected && targetsOf(square).length ? square : null);
    }
  }

  function rightClick(square: string) {
    setPremove(null);
    setSelected(null);
    setMarks((all) => (all.includes(square) ? all.filter((s) => s !== square) : [...all, square]));
  }

  // The same array while the arrows are the same: a new one erases the arrows the player drew.
  const arrowsKey = JSON.stringify(arrows.map((a) => [a.from, a.to, a.color ?? ARROW]));
  const customArrows = useMemo(() => JSON.parse(arrowsKey) as never, [arrowsKey]);

  const cancelPromotion = useCallback(() => setPromotion(null), []);

  return (
    <div
      className="board"
      data-fen={fen}
      data-check={check ?? ""}
      data-marks={marks.join(" ")}
      data-targets={targets.map((t) => t.to).sort().join(" ")}
      onPointerDownCapture={press}
    >
      <Chessboard
        ref={board as never}
        id="coach-board"
        position={position}
        boardOrientation={orientation}
        arePiecesDraggable={Boolean(onMove)}
        isDraggablePiece={({ piece }) => !premoves || piece[0] === mine}
        arePremovesAllowed={premoves}
        onPieceDrop={drop}
        // Promotions are drops like any other here: `attempt` asks for the piece.
        onPromotionCheck={() => false}
        onPieceDragBegin={() => {
          setMarks([]);
          setSelected(null);
        }}
        onPieceDragEnd={() => setHeld(null)}
        onSquareClick={click}
        onSquareRightClick={rightClick}
        customArrows={customArrows}
        customSquareStyles={squareStyles({ lastMove, premove, highlights, selected: active, marks, check, targets })}
        animationDuration={ANIMATION_MS}
      />
      {promotion && promotion.position === position && onMove && (
        <PromotionPicker
          square={promotion.to}
          orientation={orientation}
          onPick={(piece) => {
            setPromotion(null);
            attemptOwn(promotion.from, promotion.to, piece);
          }}
          onCancel={cancelPromotion}
        />
      )}
    </div>
  );
}
