import { useEffect } from "react";
import type { AnswerLine } from "../api/events";
import type { MovePreview } from "../chips";
import { next, prev, stepLabel } from "../walkthrough/line";
import { CoachText } from "./CoachText";

interface Props {
  line: AnswerLine;
  title: string; // the point the line belongs to
  positions: Record<string, string>;
  index: number; // 0: before the line; k: after its k-th move
  other: string; // who plays the player's opponent: "Coach" or "Opponent"
  onIndex: (index: number) => void;
  onChip: (preview: MovePreview) => void;
  onClose: () => void;
  back?: string; // where closing leads
}

/** "Walk me through it": the coach takes over the board and steps through an engine line. */
export function LineWalkPanel(props: Props) {
  const { line, title, positions, index, other, onIndex, onChip, onClose, back = "Back to the game" } = props;

  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement) return;
      if (event.key === "ArrowRight") onIndex(next(line, index));
      if (event.key === "ArrowLeft") onIndex(prev(line, index));
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [line, index, onIndex]);

  const total = line.steps.length;
  const step = index > 0 ? line.steps[index - 1] : undefined;
  const who = (by: "user" | "coach") => (by === "user" ? "You" : other);

  return (
    <section className="walkthrough line-walk" data-testid="line-walk">
      <header>
        <h2>The coach's line</h2>
        <button type="button" onClick={onClose}>
          {back}
        </button>
      </header>

      <p className="headline">
        <CoachText text={title} positions={positions} onChip={onChip} />
      </p>

      <div className="stepper">
        <button type="button" onClick={() => onIndex(prev(line, index))} aria-label="Previous move">
          ←
        </button>
        <span data-testid="line-position">
          {step ? `${who(step.by)}: ${stepLabel(line, index)} (move ${index} of ${total})` : "Before the line"}
        </span>
        <button type="button" onClick={() => onIndex(next(line, index))} aria-label="Next move" data-testid="line-next">
          →
        </button>
      </div>

      <p className="line-note" data-testid="line-note">
        {step ? (
          step.note ? (
            <CoachText text={step.note} positions={positions} onChip={onChip} />
          ) : (
            `${who(step.by)} ${step.by === "user" ? "play" : "plays"} ${step.san}.`
          )
        ) : (
          "The arrow shows the first move. Press → to play it."
        )}
      </p>

      <ol className="steps">
        {line.steps.map((s, i) => (
          <li key={i} className={i + 1 === index ? "step current" : "step"} onClick={() => onIndex(i + 1)}>
            <span className="by">{who(s.by)}</span> {stepLabel(line, i + 1)}
          </li>
        ))}
      </ol>
    </section>
  );
}
