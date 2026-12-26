import { useEffect } from "react";
import type { PromotionPiece } from "../board/squares";

const PIECES: { piece: PromotionPiece; name: string; glyph: string }[] = [
  { piece: "q", name: "Queen", glyph: "♛" },
  { piece: "n", name: "Knight", glyph: "♞" },
  { piece: "r", name: "Rook", glyph: "♜" },
  { piece: "b", name: "Bishop", glyph: "♝" },
];

interface Props {
  square: string; // where the pawn promotes
  orientation: "white" | "black";
  onPick: (piece: PromotionPiece) => void;
  onCancel: () => void;
}

/** The pieces a pawn can become, over its promotion square. Escape or a click elsewhere cancels. */
export function PromotionPicker({ square, orientation, onPick, onCancel }: Props) {
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (event.key === "Escape") onCancel();
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onCancel]);

  const file = square.charCodeAt(0) - "a".charCodeAt(0);
  const white = square[1] === "8";
  const column = orientation === "white" ? file : 7 - file;
  const atTop = white === (orientation === "white");

  return (
    <div className="promotion" onClick={onCancel} data-testid="promotion">
      <div
        className={`promotion-pieces ${white ? "white" : "black"} ${atTop ? "top" : "bottom"}`}
        style={{ left: `${column * 12.5}%` }}
        role="group"
        aria-label="Promote to"
        onClick={(e) => e.stopPropagation()}
      >
        {PIECES.map(({ piece, name, glyph }, i) => (
          <button key={piece} type="button" autoFocus={i === 0} aria-label={name} title={name} onClick={() => onPick(piece)}>
            {glyph}
          </button>
        ))}
      </div>
    </div>
  );
}
