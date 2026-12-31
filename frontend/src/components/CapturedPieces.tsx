import type { PieceSymbol } from "chess.js";
import type { Side } from "../api/events";
import { PIECES } from "../board/pieces";

interface Props {
  who: string; // "you", "the coach": for screen readers
  color: Side; // of the pieces taken
  pieces: PieceSymbol[];
  lead: number; // this side's lead in material; shown when ahead
  testId: string;
}

/** The pieces one side has taken. Keeps its height when there are none, so the board stays put. */
export function CapturedPieces({ who, color, pieces, lead, testId }: Props) {
  const names = pieces.map((piece) => PIECES[piece].name.toLowerCase()).join(", ");
  return (
    <div className="captured" data-testid={testId} data-pieces={pieces.join("")}>
      {pieces.length > 0 && (
        <span className={`glyphs ${color}`} role="img" aria-label={`Taken by ${who}: ${names}`}>
          {pieces.map((piece, i) => (
            <span key={i} className={piece === pieces[i - 1] ? "glyph again" : "glyph"}>
              {PIECES[piece].glyph}
            </span>
          ))}
        </span>
      )}
      {lead > 0 && <span className="lead">+{lead}</span>}
    </div>
  );
}
