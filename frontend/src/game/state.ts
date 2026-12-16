// The game as the client holds it: moves arrive and get rated through server events.

import type { GameOver, MovePlayed, Rating, SessionState, Side } from "../api/events";

export interface GameState {
  startFen: string;
  userColor: Side;
  moves: MovePlayed[];
  result: string | null;
  termination: string | null;
}

export type GameAction =
  | { type: "load"; session: SessionState }
  | { type: "move_played"; move: MovePlayed }
  | { type: "move_rated"; rating: Rating }
  | { type: "game_over"; over: GameOver };

export function initialGame(session: SessionState): GameState {
  const { game } = session;
  return {
    startFen: game.start_fen,
    userColor: game.user_color,
    moves: game.moves,
    result: game.result,
    termination: game.termination,
  };
}

export function gameReducer(state: GameState, action: GameAction): GameState {
  switch (action.type) {
    case "load":
      return initialGame(action.session);
    case "move_played": {
      // A move at an earlier ply replaces everything from there on, and the result with it.
      const kept = state.moves.slice(0, action.move.ply - 1);
      return { ...state, moves: [...kept, action.move], result: null, termination: null };
    }
    case "move_rated":
      return {
        ...state,
        moves: state.moves.map((move) =>
          move.ply === action.rating.ply && move.uci === action.rating.uci
            ? { ...move, rating: action.rating }
            : move,
        ),
      };
    case "game_over":
      return { ...state, result: action.over.result, termination: action.over.termination };
  }
}

export function currentFen(state: GameState, plies?: number): string {
  const moves = plies === undefined ? state.moves : state.moves.slice(0, plies);
  return moves.length ? moves[moves.length - 1]!.fen_after : state.startFen;
}

export function sideToMove(fen: string): Side {
  return fen.split(" ")[1] === "b" ? "black" : "white";
}

/** Who moves next at the end of the game: the player, the coach, or nobody (game over). */
export function toMove(state: GameState): "user" | "coach" | null {
  if (state.result) return null;
  return sideToMove(currentFen(state)) === state.userColor ? "user" : "coach";
}

/** The player's win% after each move (index 0 is ply 1), or null while it's unrated. */
export function userWinPcts(state: GameState): (number | null)[] {
  return state.moves.map((move) => {
    if (!move.rating) return null;
    const moverIsUser = sideToMove(move.fen_before) === state.userColor;
    const pct = move.rating.mover_win_pct_after;
    return moverIsUser ? pct : Math.round((100 - pct) * 10) / 10;
  });
}
