import { useEffect } from "react";
import type { Narration, Walkthrough } from "../api/events";
import type { MovePreview } from "../chips";
import { chartPoints, currentStep, goTo, next, prev, reveal, setQuiz, type WalkView } from "../walkthrough/stepper";
import { CoachText } from "./CoachText";
import { WinChart } from "./WinChart";

interface Props {
  walk: Walkthrough;
  narration: Narration | null;
  view: WalkView;
  onView: (view: WalkView) => void;
  onChip: (preview: MovePreview) => void;
  onClose: () => void;
}

const WHO = { user: "your", coach: "my", opponent: "your opponent's" } as const;

export function WalkthroughPanel({ walk, narration, view, onView, onChip, onClose }: Props) {
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if (event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement) return;
      if (event.key === "ArrowRight") onView(next(walk, view));
      if (event.key === "ArrowLeft") onView(prev(view));
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [walk, view, onView]);

  const texts = new Map<number, string>((narration?.steps ?? []).map((s) => [s.ply, s.text] as const));
  const step = currentStep(walk, view);
  const awaiting = view.awaiting !== null ? walk.line[view.awaiting - 1] : undefined;
  const result = view.index > 0 ? view.results[view.index] : undefined;
  const plyMove = view.index > 0 ? walk.line[view.index - 1] : undefined;

  return (
    <section className="walkthrough" data-testid="walkthrough">
      <header>
        <h2>
          Deep analysis of {WHO[walk.mover_role]} {walk.move}
        </h2>
        <button type="button" onClick={onClose}>
          Back to the game
        </button>
      </header>

      <p className="headline">
        <CoachText text={narration?.headline ?? walk.headline} positions={walk.positions} onChip={onChip} />
      </p>

      <WinChart
        points={chartPoints(walk)}
        without={walk.conversion.without_move}
        current={view.awaiting !== null ? view.awaiting - 1 : view.index}
        onSelect={(index) => onView(goTo(walk, view, index))}
      />

      <div className="stepper">
        <button type="button" onClick={() => onView(prev(view))} aria-label="Previous move">
          ←
        </button>
        <span data-testid="walk-position">
          {view.index === 0 ? "Before the move" : `${plyMove?.move} (move ${view.index} of ${walk.line.length})`}
        </span>
        <button type="button" onClick={() => onView(next(walk, view))} aria-label="Next move" data-testid="walk-next">
          →
        </button>
        <label className="quiz-toggle">
          <input
            type="checkbox"
            checked={view.quiz}
            onChange={(e) => onView(setQuiz(view, e.target.checked))}
            data-testid="quiz-toggle"
          />
          Quiz me
        </label>
      </div>

      {awaiting && (
        <div className="quiz" data-testid="quiz-prompt">
          <p>Your turn: what would {awaiting.by === "white" ? "White" : "Black"} play here? Make the move on the board.</p>
          <button type="button" onClick={() => onView(reveal(view))}>
            Show me
          </button>
        </div>
      )}
      {result && (
        <p className={result.correct ? "quiz-result correct" : "quiz-result wrong"} data-testid="quiz-result">
          <CoachText text={result.text} positions={walk.positions} onChip={onChip} />
        </p>
      )}

      <ol className="steps">
        {walk.steps.map((s) => (
          <li
            key={s.ply}
            className={s.ply === step?.ply ? "step current" : "step"}
            onClick={() => onView(goTo(walk, view, s.ply))}
          >
            <CoachText text={texts.get(s.ply) ?? s.template} positions={walk.positions} onChip={onChip} />
          </li>
        ))}
      </ol>

      {narration?.takeaway && (
        <p className="takeaway">
          <CoachText text={narration.takeaway} positions={walk.positions} onChip={onChip} />
        </p>
      )}
      <p className="check" data-testid="narration-status">
        {!narration
          ? "Writing the explanation…"
          : narration.source === "template"
            ? "Summary from the analysis"
            : "Explanation checked against the analysis"}
      </p>
    </section>
  );
}
