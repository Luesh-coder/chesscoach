import { describe, expect, it } from "vitest";
import { parseCoachText, previewMove } from "./chips";

const START = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";

describe("parseCoachText", () => {
  it("splits text and move tags", () => {
    expect(parseCoachText("Play [[move:Nf3|pos:1]] then [[move:e5|pos:2]].")).toEqual([
      { kind: "text", text: "Play " },
      { kind: "move", san: "Nf3", pos: 1 },
      { kind: "text", text: " then " },
      { kind: "move", san: "e5", pos: 2 },
      { kind: "text", text: "." },
    ]);
  });

  it("leaves malformed tags as text", () => {
    expect(parseCoachText("[[move:Nf3 pos 1]] and [[move:|pos:2]]")).toEqual([
      { kind: "text", text: "[[move:Nf3 pos 1]] and [[move:|pos:2]]" },
    ]);
  });

  it("handles a tag alone", () => {
    expect(parseCoachText("[[move:O-O|pos:3]]")).toEqual([{ kind: "move", san: "O-O", pos: 3 }]);
  });
});

describe("previewMove", () => {
  it("finds the squares of a legal move", () => {
    expect(previewMove({ "1": START }, 1, "Nf3")).toEqual({
      fen: START,
      from: "g1",
      to: "f3",
      san: "Nf3",
    });
  });

  it("refuses unknown positions and illegal moves", () => {
    expect(previewMove({ "1": START }, 2, "Nf3")).toBeNull();
    expect(previewMove({ "1": START }, 1, "Nf6")).toBeNull();
  });
});
