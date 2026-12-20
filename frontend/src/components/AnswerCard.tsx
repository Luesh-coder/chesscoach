import type { MouseEvent } from "react";
import type { Answer } from "../api/events";
import type { MovePreview } from "../chips";
import { CoachText } from "./CoachText";

interface Props {
  answer: Answer;
  positions: Record<string, string>;
  shownPoint: number | null; // the point whose board is on the board now
  onChip: (preview: MovePreview) => void;
  onShowBoard: (point: number) => void;
  onWalk: (point: number) => void;
}

/** The coach's answer laid out: the answer in one line, the points behind it (each can show its
 * board, and walk through its line), then what to do next and the lesson. */
export function AnswerCard({ answer, positions, shownPoint, onChip, onShowBoard, onWalk }: Props) {
  return (
    <div className="answer" data-testid="answer">
      <p className="summary" data-testid="answer-summary">
        <CoachText text={answer.summary} positions={positions} onChip={onChip} />
      </p>
      {answer.points.length > 0 && (
        <ul className="points">
          {answer.points.map((point, i) => {
            const show = point.board
              ? (e: MouseEvent) => {
                  // A chip inside the point shows its own move instead.
                  if (!(e.target as HTMLElement).closest("button")) onShowBoard(i);
                }
              : undefined;
            return (
              <li
                key={i}
                className={["point", point.board ? "has-board" : "", shownPoint === i ? "shown" : ""].join(" ").trim()}
                data-testid="answer-point"
                onClick={show}
                onKeyDown={point.board ? (e) => e.key === "Enter" && onShowBoard(i) : undefined}
                role={point.board ? "button" : undefined}
                tabIndex={point.board ? 0 : undefined}
                title={point.board ? "Show on the board" : undefined}
              >
                <CoachText text={point.text} positions={positions} onChip={onChip} />
                {point.line && point.line.steps.length > 0 && (
                  <button type="button" className="walk-line" data-testid="walk-line" onClick={() => onWalk(i)}>
                    Walk me through it
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {answer.next_step && (
        <p className="answer-extra">
          <span className="label">Next step</span>
          <CoachText text={answer.next_step} positions={positions} onChip={onChip} />
        </p>
      )}
      {answer.lesson && (
        <p className="answer-extra">
          <span className="label">Lesson</span>
          <CoachText text={answer.lesson} positions={positions} onChip={onChip} />
        </p>
      )}
    </div>
  );
}
