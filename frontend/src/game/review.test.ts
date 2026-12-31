import { describe, expect, it } from "vitest";
import type { ReviewMoment } from "../api/events";
import { eloText, gradeNote, momentArrows, stepMoment, tacticsNote } from "./review";

describe("review", () => {
  it("writes an Elo as a range, open at the scale's ends", () => {
    expect(eloText({ low: 900, high: 1400 })).toBe("900–1400");
    expect(eloText({ low: 600, high: 950 })).toBe("under 950");
    expect(eloText({ low: 600, high: 600 })).toBe("under 600");
    expect(eloText({ low: 1800, high: 2400 })).toBe("over 1800");
    expect(eloText({ low: null, high: null })).toBeNull();
  });

  it("says why there is no grade", () => {
    expect(gradeNote({ grade: "B", score: 91, reason: null })).toBe("91");
    expect(gradeNote({ grade: null, score: null, reason: "not_reached" })).toBe("not reached");
  });

  it("counts tactical chances", () => {
    const tactics = { grade: null, score: null, reason: null };
    expect(tacticsNote({ ...tactics, found: 3, missed: 1, allowed: 2 })).toBe("3 found, 1 missed, 2 allowed");
    expect(tacticsNote({ ...tactics, found: 0, missed: 0, allowed: 0 })).toBe("none");
  });

  it("points from the same position to the move played and the better one", () => {
    const moment = { played: { san: "a8=Q", uci: "a7a8q" }, best: { san: "Kf6", uci: "f7f6" } } as ReviewMoment;
    expect(momentArrows(moment)).toMatchObject([{ from: "a7", to: "a8" }, { from: "f7", to: "f6" }]);
  });

  it("stays on the list of mistakes when stepping", () => {
    expect([stepMoment(3, 0, 1), stepMoment(3, 2, 1), stepMoment(3, 0, -1)]).toEqual([1, 2, 0]);
  });
});
