import type { Classification } from "../api/events";
import type { Performance } from "../game/performance";
import { BADGES } from "./MoveList";

interface Props {
  user: Performance;
  other: Performance;
  otherName: string; // "Coach" or "Opponent"
  open: boolean;
  onToggle: () => void;
}

const percent = (value: number | null) => (value === null ? "–" : `${value}%`);

/** How well each side has played: its moves counted by rating, and the share that were correct. */
export function PerformancePanel({ user, other, otherName, open, onToggle }: Props) {
  const pending = user.pending + other.pending;
  return (
    <section className="performance" data-testid="performance">
      <button type="button" className="performance-toggle" aria-expanded={open} onClick={onToggle}>
        Performance <span aria-hidden="true">{open ? "▾" : "▸"}</span>
      </button>
      {open && (
        <>
          <table>
            <thead>
              <tr>
                <td />
                <th scope="col">You</th>
                <th scope="col">{otherName}</th>
              </tr>
            </thead>
            <tbody>
              <tr className="correct" data-testid="performance-correct">
                <th scope="row">Correct moves</th>
                <td>{percent(user.correct)}</td>
                <td>{percent(other.correct)}</td>
              </tr>
              {(Object.keys(BADGES) as Classification[]).map((rating) => (
                <tr key={rating} data-testid={`performance-${rating}`}>
                  <th scope="row">
                    <span className={`badge ${rating}`} aria-hidden="true">
                      {BADGES[rating].symbol}
                    </span>{" "}
                    {BADGES[rating].label}
                  </th>
                  <td>{user.counts[rating]}</td>
                  <td>{other.counts[rating]}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="check">
            Correct moves are the brilliant, best and good ones.
            {pending > 0 && ` ${pending} ${pending === 1 ? "move is" : "moves are"} still being rated.`}
          </p>
        </>
      )}
    </section>
  );
}
