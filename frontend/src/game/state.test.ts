import { describe, expect, it } from "vitest";
import type { MovePlayed, Rating } from "../api/events";
import { currentFen, gameReducer, moveLabel, toMove, userWinPcts, type GameState } from "./state";

const START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1";
const AFTER_E5 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2";

const e4: MovePlayed = {
  ply: 1, san: "e4", uci: "e2e4", by: "user", fen_before: START, fen_after: AFTER_E4, rating: null,
};
const e5: MovePlayed = {
  ply: 2, san: "e5", uci: "e7e5", by: "coach", fen_before: AFTER_E4, fen_after: AFTER_E5, rating: null,
};
const rating = (ply: number, uci: string, after: number, fen_before = START): Rating => ({
  ply, uci, fen_before, classification: "best", mover_win_pct_before: 50, mover_win_pct_after: after,
  brilliant: false, best_move: null, sacrifice: null,
});

const empty: GameState = {
  startFen: START, userColor: "white", moves: [], result: null, termination: null, unmatchedRatings: [],
};

describe("gameReducer", () => {
  it("adds moves, rates them and tracks whose move it is", () => {
    let state = gameReducer(empty, { type: "move_played", move: e4 });
    expect(toMove(state)).toBe("coach");
    state = gameReducer(state, { type: "move_played", move: e5 });
    state = gameReducer(state, { type: "move_rated", rating: rating(1, "e2e4", 55) });
    state = gameReducer(state, { type: "move_rated", rating: rating(2, "e7e5", 48, AFTER_E4) });
    expect(currentFen(state)).toBe(AFTER_E5);
    expect(toMove(state)).toBe("user");
    expect(userWinPcts(state)).toEqual([55, 52]);
  });

  it("drops a rating for a move that was replaced", () => {
    let state = gameReducer(empty, { type: "move_played", move: e4 });
    state = gameReducer(state, { type: "move_rated", rating: rating(1, "d2d4", 55) });
    expect(state.moves[0]!.rating).toBeNull();
  });

  it("keeps a rating that comes before its move, and applies it when the move arrives", () => {
    let state = gameReducer(empty, { type: "move_rated", rating: rating(1, "e2e4", 55) });
    expect(state.moves).toEqual([]);
    state = gameReducer(state, { type: "move_played", move: e4 });
    expect(state.moves[0]!.rating?.mover_win_pct_after).toBe(55);
    expect(state.unmatchedRatings).toEqual([]);
  });

  it("never applies a rating of the same move from another position", () => {
    // Ply 2 e7e5, but after 1. d4: not the e5 that is played after 1. e4.
    const AFTER_D4 = "rnbqkbnr/pppppppp/8/8/3P4/8/PPP1PPPP/RNBQKBNR b KQkq - 0 1";
    let state = gameReducer(empty, { type: "move_played", move: e4 });
    state = gameReducer(state, { type: "move_rated", rating: rating(2, "e7e5", 48, AFTER_D4) });
    state = gameReducer(state, { type: "move_played", move: e5 });
    expect(state.moves[1]!.rating).toBeNull();
  });

  it("replaces moves from an earlier ply and clears the result", () => {
    let state = gameReducer(empty, { type: "move_played", move: e4 });
    state = gameReducer(state, { type: "move_played", move: e5 });
    state = gameReducer(state, { type: "game_over", over: { result: "1-0", termination: "x" } });
    expect(toMove(state)).toBeNull();
    const d4 = { ...e4, san: "d4", uci: "d2d4" };
    state = gameReducer(state, { type: "move_played", move: d4 });
    expect(state.moves.map((m) => m.san)).toEqual(["d4"]);
    expect(state.result).toBeNull();
  });
});

describe("moveLabel", () => {
  it("numbers White's and Black's moves", () => {
    expect(moveLabel(e4)).toBe("1. e4");
    expect(moveLabel(e5)).toBe("1... e5");
  });
});
