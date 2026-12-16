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

export interface CoachText {
  text: string;
  check_status: CheckStatus;
  positions: Record<string, string>;
}

export interface ShowOnBoard {
  type: "show_on_board";
  pos: number;
  fen: string;
  arrows: { from: string; to: string }[];
  highlights: string[];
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
  | { event: "ui_event"; data: ShowOnBoard }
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
  "ui_event",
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

export interface Me {
  id: string;
  display_name: string;
  profile: { rating: number | null; rating_source: string | null };
}
