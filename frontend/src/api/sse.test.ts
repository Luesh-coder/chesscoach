import { describe, expect, it } from "vitest";
import { readEvents } from "./client";
import { SseParser } from "./sse";

describe("SseParser", () => {
  it("parses events split across chunks", () => {
    const parser = new SseParser();
    expect(parser.push('event: status\r\ndata: {"text":')).toEqual([]);
    expect(parser.push('"hi"}\r\n\r\n: ping\r\n\r\nevent: done\ndata: {}\n\n')).toEqual([
      { event: "status", data: '{"text":"hi"}' },
      { event: "done", data: "{}" },
    ]);
  });

  it("joins data lines and defaults the name", () => {
    expect(new SseParser().push("data: a\ndata: b\n\n")).toEqual([
      { event: "message", data: "a\nb" },
    ]);
  });
});

describe("readEvents", () => {
  it("yields typed events and stops at done", async () => {
    const text =
      'event: status\ndata: {"text":"x"}\n\nevent: unknown\ndata: {}\n\n' +
      "event: done\ndata: {}\n\nevent: status\ndata: {}\n\n";
    const body = new Response(text).body!;
    const names = [];
    for await (const event of readEvents(body)) names.push(event.event);
    expect(names).toEqual(["status", "done"]);
  });
});
