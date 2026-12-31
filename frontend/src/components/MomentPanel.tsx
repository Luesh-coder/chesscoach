import { useEffect } from "react";
import type { ReviewMoment, RetryResult } from "../api/events";
import type { MovePreview } from "../chips";
import { stepMoment } from "../game/review";
import { CoachText } from "./CoachText";
import { BADGES } from "./MoveList";

interface Props {
  moment: ReviewMoment;
  index: number;
  count: number;
  positions: Record<string, string>;
  /** The player is looking for the better move themselves: what became of their last try. */
  retry: { result: RetryResult | null; checking: boolean } | null;
  onIndex: (index: number) => void;
  onRetry: () => void;
  onShow: () => void; // the better move, ending a retry
  onLine: (which: "better" | "punish") => void;
  onChip: (preview: MovePreview) => void;
  onClose: () => void;
}

/** One of the player's mistakes: the better move and why, or a second try at finding it. */
export function MomentPanel(props: Props) {
  const { moment, index, count, positions, retry, onIndex, onRetry, onShow, onLine, onChip, onClose } = props;

  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const { target } = event;
      if (target instanceof HTMLTextAreaElement) return;
      if (target instanceof HTMLInputElement && target.type !== "checkbox") return;
      if (event.key === "ArrowLeft") onIndex(stepMoment(count, index, -1));
      if (event.key === "ArrowRight") onIndex(stepMoment(count, index, 1));
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [count, index, onIndex]);

  const { symbol, label } = BADGES[moment.classification];
  return (
    <section className="walkthrough" data-testid="moment">
      <header>
        <h2>
          <span className={`badge ${moment.classification}`} aria-hidden="true">
            {symbol}
          </span>{" "}
          {moment.label}: {label.toLowerCase()}
        </h2>
        <button type="button" onClick={onClose}>
          Back to the review
        </button>
      </header>
      <div className="stepper">
        <button type="button" aria-label="Previous mistake" disabled={index === 0} onClick={() => onIndex(index - 1)}>
          ←
        </button>
        <span data-testid="moment-position">
          {index + 1} of {count}
        </span>
        <button type="button" aria-label="Next mistake" disabled={index === count - 1} onClick={() => onIndex(index + 1)}>
          →
        </button>
      </div>
      {retry ? (
        <>
          <p
            className={retry.result ? `quiz-result ${retry.result.correct ? "correct" : "wrong"}` : undefined}
            data-testid="retry-text"
          >
            {retry.result?.text ?? (retry.checking ? "Checking your move…" : "Find a better move on the board.")}
          </p>
          <div className="actions">
            {retry.result && !retry.result.correct && (
              <button type="button" onClick={onRetry}>
                Try again
              </button>
            )}
            <button type="button" onClick={onShow}>
              {retry.result?.correct ? "Back to the explanation" : "Show the better move"}
            </button>
          </div>
        </>
      ) : (
        <>
          <p data-testid="moment-note">
            <CoachText text={moment.note} positions={positions} onChip={onChip} />
          </p>
          <p className="check">
            Your win% went from {moment.win_pct_before}% to {moment.win_pct_after}%.
          </p>
          <div className="actions">
            <button type="button" onClick={() => onLine("better")}>
              Walk me through it
            </button>
            {moment.punish_line && (
              <button type="button" onClick={() => onLine("punish")}>
                What went wrong
              </button>
            )}
            <button type="button" onClick={onRetry}>
              Retry
            </button>
          </div>
        </>
      )}
    </section>
  );
}
