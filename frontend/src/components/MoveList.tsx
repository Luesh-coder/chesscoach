import type { Classification, MovePlayed } from "../api/events";
import { sideToMove } from "../game/state";

export const BADGES: Record<Classification, { symbol: string; label: string }> = {
  brilliant: { symbol: "!!", label: "Brilliant" },
  best: { symbol: "★", label: "Best" },
  good: { symbol: "✓", label: "Good" },
  inaccuracy: { symbol: "?!", label: "Inaccuracy" },
  mistake: { symbol: "?", label: "Mistake" },
  blunder: { symbol: "??", label: "Blunder" },
};

interface Props {
  moves: MovePlayed[];
  selected: number; // the ply shown on the board (0 = start)
  onSelect: (ply: number) => void;
  onDeepAnalysis: (ply: number) => void;
}

export function MoveList({ moves, selected, onSelect, onDeepAnalysis }: Props) {
  const rows: { number: number; white?: MovePlayed; black?: MovePlayed }[] = [];
  for (const move of moves) {
    const [, side, , , , full] = move.fen_before.split(" ");
    const number = Number(full);
    if (side === "w" || rows.length === 0) rows.push({ number });
    const row = rows[rows.length - 1]!;
    if (sideToMove(move.fen_before) === "white") row.white = move;
    else row.black = move;
  }
  return (
    <ol className="moves" data-testid="move-list">
      <li>
        <button type="button" className={selected === 0 ? "move selected" : "move"} onClick={() => onSelect(0)}>
          Start
        </button>
      </li>
      {rows.map((row) => (
        <li key={row.number} className="move-row">
          <span className="move-number">{row.number}.</span>
          <MoveCell move={row.white} selected={selected} onSelect={onSelect} onDeep={onDeepAnalysis} />
          <MoveCell move={row.black} selected={selected} onSelect={onSelect} onDeep={onDeepAnalysis} />
        </li>
      ))}
    </ol>
  );
}

function MoveCell({
  move,
  selected,
  onSelect,
  onDeep,
}: {
  move?: MovePlayed;
  selected: number;
  onSelect: (ply: number) => void;
  onDeep: (ply: number) => void;
}) {
  if (!move) return <span className="move-cell" />;
  const badge = move.rating ? BADGES[move.rating.classification] : null;
  return (
    <span className="move-cell">
      <button
        type="button"
        className={`move by-${move.by}${selected === move.ply ? " selected" : ""}`}
        onClick={() => onSelect(move.ply)}
        data-testid={`move-${move.ply}`}
      >
        {move.san}
        {badge ? (
          <span className={`badge ${move.rating!.classification}`} title={badge.label}>
            {badge.symbol}
          </span>
        ) : (
          <span className="badge pending" title="Rating…">
            ·
          </span>
        )}
      </button>
      {move.rating?.brilliant && (
        <button
          type="button"
          className="deep-button"
          data-testid={`deep-${move.ply}`}
          onClick={() => onDeep(move.ply)}
        >
          Deep analysis
        </button>
      )}
    </span>
  );
}
