import { parseCoachText, previewMove, type MovePreview } from "../chips";

interface Props {
  text: string;
  positions: Record<string, string>;
  onChip?: (preview: MovePreview) => void;
}

/** A coach text with its moves as chips; a chip puts its move on the board. */
export function CoachText({ text, positions, onChip }: Props) {
  return (
    <>
      {parseCoachText(text).map((segment, i) => {
        if (segment.kind === "text") return <span key={i}>{segment.text}</span>;
        const preview = previewMove(positions, segment.pos, segment.san);
        if (!preview) return <span key={i}>{segment.san}</span>;
        return (
          <button
            key={i}
            type="button"
            className="chip"
            data-testid="move-chip"
            onClick={() => onChip?.(preview)}
          >
            {preview.san}
          </button>
        );
      })}
    </>
  );
}
