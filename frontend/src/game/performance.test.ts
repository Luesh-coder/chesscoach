import { describe, expect, it } from "vitest";
import type { Classification, MovePlayed, Role } from "../api/events";
import { performanceOf } from "./performance";

const move = (by: Role, classification?: Classification) =>
  ({ by, rating: classification ? { classification } : null }) as MovePlayed;

describe("performanceOf", () => {
  it("counts each side's ratings; brilliant, best and good moves are correct", () => {
    const { user, other } = performanceOf([
      move("user", "brilliant"), move("coach", "blunder"),
      move("user", "best"), move("opponent", "good"),
      move("user", "good"), move("user", "inaccuracy"), move("user", "mistake"), move("user", "blunder"),
    ]);
    expect(user).toEqual({
      counts: { brilliant: 1, best: 1, good: 1, inaccuracy: 1, mistake: 1, blunder: 1 }, correct: 50, pending: 0,
    });
    expect(other).toMatchObject({ correct: 50, counts: { blunder: 1, good: 1 } });
  });

  it("leaves unrated moves out of the percentage", () => {
    const { user, other } = performanceOf([
      move("user", "best"), move("user", "good"), move("user", "mistake"), move("user"),
    ]);
    expect(user).toMatchObject({ correct: 67, pending: 1 });
    expect(other).toMatchObject({ correct: null, pending: 0 });
  });
});
