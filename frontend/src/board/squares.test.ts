import { describe, expect, it } from "vitest";
import { checkedKing, legalTargets, play, squareStyles } from "./squares";

const START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const PROMOTE = "1n5k/P7/8/8/8/8/8/K7 w - - 0 1";
const squares = (fen: string, from: string) => legalTargets(fen, from).map((t) => t.to).sort();

describe("legalTargets", () => {
  it("lists a piece's moves, and nothing for the side not to move", () => {
    expect(squares(START, "g1")).toEqual(["f3", "h3"]);
    expect(squares(START, "g8")).toEqual([]);
    expect(squares(START, "e5")).toEqual([]);
    expect(legalTargets("not a fen", "e2")).toEqual([]);
  });

  it("includes castling, and marks en passant as a capture", () => {
    expect(squares("4k3/8/8/8/8/8/8/R3K2R w KQ - 0 1", "e1")).toEqual(["c1", "d1", "d2", "e2", "f1", "f2", "g1"]);
    expect(legalTargets("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "e5")).toEqual(
      expect.arrayContaining([{ to: "d6", capture: true }, { to: "e6", capture: false }]),
    );
  });

  it("keeps a pinned piece on its line", () => {
    expect(squares("4r1k1/8/8/8/8/8/4R3/4K3 w - - 0 1", "e2")).toEqual(["e3", "e4", "e5", "e6", "e7", "e8"]);
    expect(squares("4r1k1/8/8/8/8/8/4N3/4K3 w - - 0 1", "e2")).toEqual([]);
  });

  it("lists a promotion square once", () => {
    expect(legalTargets(PROMOTE, "a7")).toHaveLength(2);
    expect(legalTargets(PROMOTE, "a7")).toContainEqual({ to: "b8", capture: true });
  });
});

describe("checkedKing", () => {
  it("finds either side's king in check", () => {
    expect(checkedKing(START)).toBeNull();
    expect(checkedKing("4r1k1/8/8/8/8/8/8/4K3 w - - 0 1")).toBe("e1");
    expect(checkedKing("4k3/8/8/8/8/8/8/4RK2 b - - 0 1")).toBe("e8");
  });
});

describe("play", () => {
  it("plays a legal move and refuses others", () => {
    expect(play(START, "e2", "e4")).toMatchObject({ kind: "move", uci: "e2e4" });
    expect(play(START, "e2", "e5").kind).toBe("illegal");
  });

  it("asks for the piece of a promotion, then plays it", () => {
    expect(play(PROMOTE, "a7", "a8").kind).toBe("promotion");
    const played = play(PROMOTE, "a7", "b8", "n");
    expect(played).toMatchObject({ kind: "move", uci: "a7b8n" });
    expect(played.kind === "move" && played.fen).toMatch(/^1N5k\//);
  });
});

describe("squareStyles", () => {
  it("layers what shares a square, dots on top", () => {
    const styles = squareStyles({
      lastMove: { from: "e2", to: "e4" }, marks: ["e4"], targets: [{ to: "e4", capture: true }],
    });
    expect(Object.keys(styles).sort()).toEqual(["e2", "e4"]);
    expect(styles.e2!.background.match(/gradient/g)).toHaveLength(1);
    expect(styles.e4!.background.match(/gradient/g)).toHaveLength(3);
    expect(styles.e4!.background).toMatch(/^radial/);
  });
});
