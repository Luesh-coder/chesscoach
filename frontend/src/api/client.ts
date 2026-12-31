// The coach API. Requests go to /api, which the dev server forwards to the backend.

import {
  EVENT_NAMES,
  type GameReview,
  type ListedSession,
  type Me,
  type RetryResult,
  type ReviewSummary,
  type ServerEvent,
  type SessionState,
} from "./events";
import { SseParser } from "./sse";

const BASE = "/api";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly detail: unknown,
  ) {
    super(typeof detail === "object" && detail && "message" in detail ? String(detail.message) : `HTTP ${status}`);
  }
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(BASE + path, {
    ...init,
    headers: { "content-type": "application/json", ...init?.headers },
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, body?.detail ?? body);
  return body as T;
}

export interface NewSession {
  user_color: "white" | "black";
  opponent_rating?: number;
  rating?: number;
  pgn?: string;
  start_fen?: string;
}

export const api = {
  me: () => json<Me>("/me"),
  setRating: (rating: number) =>
    json<Me>("/me/profile", { method: "PATCH", body: JSON.stringify({ rating }) }),
  createSession: (body: NewSession) =>
    json<SessionState>("/coach/sessions", {
      method: "POST",
      body: JSON.stringify({ mode: "sparring", ...body }),
    }),
  /** The player's games that have no result yet, the last played first. */
  unfinished: () => json<{ sessions: ListedSession[] }>("/coach/sessions?unfinished=true"),
  session: (id: string) => json<SessionState>(`/coach/sessions/${id}`),
  /** A finished game's review, with the coach's summary if it was written before. */
  review: (id: string) => json<GameReview>(`/coach/sessions/${id}/review`),
  /** Have the coach write the summary. Null when it can't: `reason` says why. */
  reviewSummary: (id: string) =>
    json<{ summary: ReviewSummary | null; reason: string | null }>(`/coach/sessions/${id}/review/summary`, {
      method: "POST",
    }),
  /** Judge a second try at the mistake made at `ply`. */
  retryMove: (id: string, ply: number, uci: string) =>
    json<RetryResult>(`/coach/sessions/${id}/review/retry`, { method: "POST", body: JSON.stringify({ ply, uci }) }),
};

export type BoardEvent =
  | { type: "move"; uci: string; ply?: number }
  | { type: "coach_move"; ply?: number }
  | { type: "resign" }
  | { type: "deep_analysis"; ply: number }
  | { type: "quiz_guess"; ply: number; line_ply: number; uci: string };

/** Post a question (`ply`: the earlier move it is about, 0 for the start) or board event; yields the reply's events until ``done``. */
export async function* send(
  sessionId: string,
  body: { text: string; ply?: number } | { board_event: BoardEvent },
  signal?: AbortSignal,
): AsyncGenerator<ServerEvent> {
  const response = await fetch(`${BASE}/coach/sessions/${sessionId}/messages`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "text/event-stream" },
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok || !response.body) {
    const detail = await response.json().catch(() => null);
    throw new ApiError(response.status, detail?.detail ?? detail);
  }
  yield* readEvents(response.body);
}

/** Server-sent events from a stream, typed; unknown event names are skipped.
 *
 * `BufferSource` is what `TextDecoderStream` accepts. TypeScript 5.7+ types a plain `Uint8Array`
 * as `Uint8Array<ArrayBufferLike>`, which doesn't pipe into it, so the parameter takes the
 * decoder's own input type; `response.body` fits either way. */
export async function* readEvents(body: ReadableStream<BufferSource>): AsyncGenerator<ServerEvent> {
  const reader = body.pipeThrough(new TextDecoderStream()).getReader();
  const parser = new SseParser();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    for (const raw of parser.push(value)) {
      if (!EVENT_NAMES.has(raw.event as ServerEvent["event"])) continue;
      const event = { event: raw.event, data: JSON.parse(raw.data) } as ServerEvent;
      yield event;
      if (event.event === "done") return;
    }
  }
}
