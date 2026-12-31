import type { GameElo, GameReview, PhaseGrade, ReviewSide, ReviewSummary } from "../api/events";
import type { MovePreview } from "../chips";
import { eloText, gradeNote, tacticsNote } from "../game/review";
import { CoachText } from "./CoachText";
import { BADGES } from "./MoveList";

const GRADES = [
  ["opening", "Opening"],
  ["tactics", "Tactics"],
  ["moves", "Moves"],
  ["endgame", "Endgame"],
] as const;

function Grade({ grade, note = gradeNote(grade) }: { grade: PhaseGrade; note?: string }) {
  return (
    <td>
      {grade.grade && <span className={`grade grade-${grade.grade}`}>{grade.grade}</span>}{" "}
      <span className="grade-note">{note}</span>
    </td>
  );
}

function Elo({ elo }: { elo: GameElo }) {
  const text = eloText(elo);
  return <td>{text ? <strong>{text}</strong> : <span className="grade-note">too few moves to tell</span>}</td>;
}

const accuracy = (side: ReviewSide) => (side.accuracy === null ? "–" : `${side.accuracy.toFixed(1)}%`);

/** The review's rows of the performance table: each side's Elo, accuracy and grades. */
export function ReviewRows({ review }: { review: GameReview }) {
  const { user, other } = review;
  return (
    <>
      <tr data-testid="review-elo">
        <th scope="row">Game Elo</th>
        <Elo elo={user.elo} />
        <Elo elo={other.elo} />
      </tr>
      <tr data-testid="review-accuracy">
        <th scope="row">Accuracy</th>
        <td>{accuracy(user)}</td>
        <td>{accuracy(other)}</td>
      </tr>
      {GRADES.map(([name, label]) => (
        <tr key={name} data-testid={`review-${name}`}>
          <th scope="row">{label}</th>
          {[user.grades, other.grades].map((grades, side) => (
            <Grade key={side} grade={grades[name]} note={name === "tactics" ? tacticsNote(grades.tactics) : undefined} />
          ))}
        </tr>
      ))}
    </>
  );
}

export type SummaryState = { kind: "writing" } | { kind: "ready"; summary: ReviewSummary } | { kind: "none"; why: string };

interface Props {
  review: GameReview;
  summary: SummaryState;
  strength: number | null; // the coach's setting; null for an imported game's opponent
  onChip: (preview: MovePreview) => void;
  onMoment: (index: number) => void;
}

/** What the review says in words: the opening, the coach's summary, and the player's mistakes. */
export function ReviewDetails({ review, summary, strength, onChip, onMoment }: Props) {
  return (
    <div className="review" data-testid="review">
      <p className="check">
        Game Elo is the coach strength that plays about this accurately. One game only gives a rough range, from the
        moves that still mattered.
        {strength !== null && ` The coach was set to ${strength}.`}
      </p>
      {review.opening && (
        <p data-testid="opening-name">
          <strong>{review.opening.name}</strong> <span className="grade-note">{review.opening.eco}</span>
        </p>
      )}
      <Summary state={summary} onChip={onChip} />
      <h3>{review.moments.length ? "Where you could have played better" : "No inaccuracies, mistakes or blunders"}</h3>
      <ol className="moments">
        {review.moments.map((moment, i) => (
          <li key={moment.ply}>
            <button type="button" data-testid={`moment-${moment.ply}`} onClick={() => onMoment(i)}>
              <span className={`badge ${moment.classification}`} title={BADGES[moment.classification].label}>
                {BADGES[moment.classification].symbol}
              </span>
              <span>{moment.label}</span>
              <span className="grade-note">
                {moment.win_pct_before}% → {moment.win_pct_after}%
              </span>
            </button>
          </li>
        ))}
      </ol>
    </div>
  );
}

function Summary({ state, onChip }: { state: SummaryState; onChip: (preview: MovePreview) => void }) {
  if (state.kind !== "ready") {
    return (
      <p className="status" data-testid="review-summary">
        {state.kind === "writing" ? "The coach is writing a summary…" : state.why}
      </p>
    );
  }
  const { summary } = state;
  const parts = [
    ["", summary.overview],
    ["What went well", summary.went_well],
    ["What to work on", summary.work_on],
    ["Lesson", summary.lesson],
  ] as const;
  return (
    <div className="answer" data-testid="review-summary">
      {parts.map(
        ([label, text]) =>
          text && (
            <p key={label} className={label ? "answer-extra" : "summary"}>
              {label && <span className="label">{label}</span>}
              <CoachText text={text} positions={summary.positions} onChip={onChip} />
            </p>
          ),
      )}
    </div>
  );
}
