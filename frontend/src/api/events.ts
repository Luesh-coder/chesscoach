// The server-sent events the coach API streams. Mirrors backend/app/api/events.py:
// change both together.

export type Side = "white" | "black";
export type Role = "user" | "coach" | "opponent";
export type Classification = "brilliant" | "best" | "good" | "inaccuracy" | "mistake" | "blunder";
export type Band = "beginner" | "intermediate" | "advanced";
export type CheckStatus = "passed" | "repaired" | "partial" | "template";

export interface Sacrifice {
  points: number;
  squares: string[];
  accepted: boolean | null;
}

export interface Rating {
  ply: number;
  uci: string;
  fen_before: string;
  classification: Classification;
  mover_win_pct_before: number;
  mover_win_pct_after: number;
  brilliant: boolean;
  best_move: string | null;
  sacrifice: Sacrifice | null;
}

export interface MovePlayed {
  ply: number;
  san: string;
  uci: string;
  by: Role;
  fen_before: string;
  fen_after: string;
  rating: Rating | null;
}

export interface GameOver {
  result: string;
  termination: string;
}

export interface PositionRef {
  pos: number;
  fen: string;
  side_to_move: Side;
}

export interface Alternative {
  move: string;
  mover_win_pct: number;
  line: string[];
}

export interface LinePly {
  ply: number;
  move: string;
  uci: string;
  by: Side;
  position: PositionRef;
  mover_win_pct: number;
  eval: string | null;
  material: number;
  is_best: boolean;
  only_move: boolean | null;
  alternative: Alternative | null;
  motifs: string[];
}

export interface Defence {
  move: string;
  mover_win_pct: number;
  accepts: boolean | null;
  line: string[];
}

export interface Conversion {
  with_move: number;
  without_move: number | null;
  if_accepted: number | null;
  if_declined: number | null;
  end_of_line: number;
  material_low: number;
  material_end: number;
}

export interface KeyMoment {
  ply: number;
  kind: string;
  by: Side;
  summary: string;
}

export interface WalkStep {
  ply: number;
  kinds: string[];
  template: string;
  motifs: string[];
}

export interface Walkthrough {
  game_ply: number;
  band: Band;
  mover_role: Role;
  positions: Record<string, string>;
  headline: string;
  steps: WalkStep[];
  quiz_plies: number[];
  position: PositionRef;
  position_after: PositionRef;
  move: string;
  uci: string;
  mover: Side;
  verdict: {
    classification: Classification;
    is_best: boolean;
    only_move: boolean;
    mover_win_pct_before: number;
    mover_win_pct_after: number;
    alternative: Alternative | null;
  };
  sacrifice: Sacrifice | null;
  threat: { move: string; mover_win_pct: number; line: string[] } | null;
  defences: Defence[];
  line: LinePly[];
  ends_in: "checkmate" | "stalemate" | null;
  conversion: Conversion;
  payoff: { ply: number; kind: string; material: number } | null;
  key_moments: KeyMoment[];
}

export interface Narration {
  game_ply: number;
  headline: string;
  steps: { ply: number; text: string }[];
  takeaway: string;
  check_status: CheckStatus;
  source: "model" | "cache" | "template";
}

export interface QuizResult {
  game_ply: number;
  line_ply: number;
  correct: boolean;
  guess: { san: string; uci: string; mover_win_pct: number; classification: Classification };
  answer: { san: string; uci: string; mover_win_pct: number };
  text: string;
}

// The coach's answer to a question, laid out as a card. Its texts write moves as tags (see
// chips.ts), whose positions are the text event's `positions`.

export interface AnswerBoard {
  fen: string;
  arrows: { from: string; to: string }[];
  highlights: string[];
}

export interface LineStep {
  san: string;
  uci: string;
  by: "user" | "coach";
  fen: string; // the position after this step's move
  note: string; // "" when the coach has nothing to add
}

export interface AnswerLine {
  start_fen: string;
  steps: LineStep[];
}

export interface AnswerPoint {
  text: string;
  board: AnswerBoard | null;
  line: AnswerLine | null;
}

export interface Answer {
  summary: string;
  points: AnswerPoint[];
  next_step: string;
  lesson: string;
}

export interface CoachText {
  text: string; // the answer as plain text
  check_status: CheckStatus;
  positions: Record<string, string>;
  answer: Answer | null; // null for the plain fallbacks
}

export type ServerEvent =
  | { event: "status"; data: { text: string } }
  | { event: "move_played"; data: MovePlayed }
  | { event: "move_rated"; data: Rating }
  | { event: "game_over"; data: GameOver }
  | { event: "rating_done"; data: { game_id: string } }
  | { event: "walkthrough"; data: Walkthrough }
  | { event: "narration"; data: Narration }
  | { event: "text"; data: CoachText }
  | { event: "quiz_result"; data: QuizResult }
  | { event: "error"; data: { code: string; message: string } }
  | { event: "done"; data: Record<string, never> };

export const EVENT_NAMES = new Set<ServerEvent["event"]>([
  "status",
  "move_played",
  "move_rated",
  "game_over",
  "rating_done",
  "walkthrough",
  "narration",
  "text",
  "quiz_result",
  "error",
  "done",
]);

// GET /coach/sessions/{id}

export interface SessionMessage {
  id: number;
  role: "user" | "assistant";
  kind: "text" | "board_event" | "narration";
  content: string | null;
  data: Record<string, unknown> | null;
  check_status: CheckStatus | null;
  created_at: string;
}

export interface SessionState {
  id: string;
  mode: "sparring";
  status: string;
  level: { rating: number; band: Band };
  game: {
    id: string;
    source: "play" | "pgn";
    start_fen: string;
    user_color: Side;
    opponent_rating: number;
    result: string | null;
    termination: string | null;
    headers: Record<string, string>;
    moves: MovePlayed[];
    to_move: "user" | "coach" | null;
  };
  messages: SessionMessage[];
}

// GET /coach/sessions/{id}/review: see backend/app/games/review.py

/** A range on the coach's strength scale, 600 to 2400; null: too few moves to tell. */
export interface GameElo {
  low: number | null; // 600: or weaker
  high: number | null; // 2400: or stronger
}

export interface PhaseGrade {
  grade: string | null; // A to F
  score: number | null; // 0 to 100
  reason: "not_reached" | "custom_start" | "no_moves" | "too_few_moves" | "too_few_chances" | null;
}

export interface TacticsGrade extends PhaseGrade {
  found: number;
  missed: number;
  allowed: number;
}

export interface ReviewSide {
  elo: GameElo;
  accuracy: number | null;
  grades: { opening: PhaseGrade; tactics: TacticsGrade; moves: PhaseGrade; endgame: PhaseGrade };
}

/** One of the player's inaccuracies, mistakes or blunders. */
export interface ReviewMoment {
  ply: number;
  pos: number;
  label: string;
  classification: Classification;
  tactic: "found" | "missed" | "allowed" | null;
  note: string; // moves as tags, whose positions are the review's
  fen: string; // before the move
  played: { san: string; uci: string };
  best: { san: string; uci: string };
  win_pct_before: number;
  win_pct_after: number;
  better_line: AnswerLine;
  punish_line: AnswerLine | null; // the move played, then the reply that shows what was wrong
}

export interface ReviewSummary {
  overview: string;
  went_well: string;
  work_on: string;
  lesson: string;
  check_status: CheckStatus;
  positions: Record<string, string>;
}

export interface GameReview {
  result: string;
  termination: string;
  unrated: number;
  opening: { eco: string; name: string } | null;
  user: ReviewSide;
  other: ReviewSide;
  moments: ReviewMoment[];
  positions: Record<string, string>;
  summary: ReviewSummary | null; // null: not written yet
}

export interface RetryResult {
  correct: boolean;
  guess: { san: string; uci: string; mover_win_pct: number; classification: Classification };
  text: string;
}

// GET /coach/sessions

export interface ListedSession {
  id: string;
  source: "play" | "pgn";
  user_color: Side;
  opponent_rating: number;
  result: string | null;
  plies: number;
  last_move: string;
  fen: string; // after the last move
  to_move: "user" | "coach" | null;
  played_at: string;
}

export interface Me {
  id: string;
  display_name: string;
  profile: { rating: number | null; rating_source: string | null };
}
