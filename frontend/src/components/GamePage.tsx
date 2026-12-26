import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { ApiError, api, send, type BoardEvent } from "../api/client";
import type { Answer, AnswerLine, Narration, Rating, SessionState, Walkthrough } from "../api/events";
import type { MovePreview } from "../chips";
import { currentFen, gameReducer, initialGame, moveLabel, sideToMove, toMove, userWinPcts } from "../game/state";
import { loadClickToMove, saveClickToMove } from "../settings";
import { lineBoard } from "../walkthrough/line";
import { answered, boardAt, startWalk, type WalkView } from "../walkthrough/stepper";
import { AskBox, type ChatEntry, type PointRef } from "./AskBox";
import { Board, type Arrow } from "./Board";
import { LineWalkPanel } from "./LineWalkPanel";
import { MoveList } from "./MoveList";
import { WalkthroughPanel } from "./WalkthroughPanel";
import { WinGraph } from "./WinGraph";

interface Preview {
  fen: string;
  arrows: Arrow[];
  highlights: string[];
  point?: PointRef; // the answer's point this board belongs to
}

/** "Walk me through it": an engine line from one of the coach's answers, stepped through. */
interface LineWalk {
  line: AnswerLine;
  title: string;
  positions: Record<string, string>;
  index: number;
}

interface Walk {
  data: Walkthrough;
  narration: Narration | null;
  view: WalkView;
}

/** What a request in flight is: a turn (the player's move and the coach's reply, or the coach's
 * move alone), or anything else (a question, a deep analysis, a quiz guess). */
type Running = "turn" | "other";

/** The player's move, shown on the board before the server confirms it. */
interface Sent {
  ply: number;
  uci: string;
  fen: string;
}

type Body = { text: string; ply?: number } | { board_event: BoardEvent };

function chatFrom(session: SessionState): ChatEntry[] {
  return session.messages
    .filter((m) => m.kind === "text" && m.content)
    .map((m) => ({
      role: m.role,
      text: m.content!,
      positions: (m.data?.positions as Record<string, string> | undefined) ?? {},
      answer: (m.data?.answer as Answer | null | undefined) ?? null,
      about: m.data?.label as string | undefined,
    }));
}

export function GamePage({ session }: { session: SessionState }) {
  const [game, dispatch] = useReducer(gameReducer, session, initialGame);
  const [viewPly, setViewPly] = useState<number | null>(null); // null: the live position
  const [preview, setPreview] = useState<Preview | null>(null);
  const [walk, setWalk] = useState<Walk | null>(null);
  const [lineWalk, setLineWalk] = useState<LineWalk | null>(null);
  const [quizOn, setQuizOn] = useState(false);
  const [chat, setChat] = useState<ChatEntry[]>(() => chatFrom(session));
  const [running, setRunning] = useState<Running | null>(null);
  const busy = running !== null;
  const [sent, setSent] = useState<Sent | null>(null);
  // A move made while the previous turn's request was still closing: sent when it has.
  const queued = useRef<Body | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);
  const [clickToMove, setClickToMove] = useState(loadClickToMove);

  const run = useCallback(
    async (body: Body) => {
      const turn = "board_event" in body && ["move", "coach_move"].includes(body.board_event.type);
      setRunning(turn ? "turn" : "other");
      setError(null);
      try {
        for await (const event of send(session.id, body)) {
          switch (event.event) {
            case "status":
              setStatus(event.data.text);
              break;
            case "move_played": {
              const ply = event.data.ply;
              dispatch({ type: "move_played", move: event.data });
              setSent((s) => (s && s.ply === ply ? null : s));
              setViewPly(null);
              setPreview(null);
              break;
            }
            case "move_rated":
              dispatch({ type: "move_rated", rating: event.data });
              break;
            case "game_over":
              dispatch({ type: "game_over", over: event.data });
              break;
            case "walkthrough":
              setLineWalk(null);
              setWalk({ data: event.data, narration: null, view: startWalk(quizOn) });
              break;
            case "narration":
              setWalk((w) => (w ? { ...w, narration: event.data } : w));
              break;
            case "quiz_result":
              setWalk((w) => (w ? { ...w, view: answered(w.view, event.data) } : w));
              break;
            case "text": {
              const { text, positions, answer } = event.data;
              setChat((c) => [...c, { role: "assistant", text, positions, answer }]);
              break;
            }
            case "error":
              setError(event.data.message);
              break;
          }
        }
      } catch (e) {
        setError(e instanceof ApiError ? e.message : "The connection to the coach failed.");
      } finally {
        // A move that wasn't played (refused, or the connection failed) leaves the board, unless
        // it is the queued one, which goes next.
        const keep = queued.current !== null;
        setSent((s) => (keep ? s : null));
        setRunning(null);
        setStatus(null);
      }
    },
    [session.id, quizOn],
  );

  useEffect(() => {
    if (running !== null || !queued.current) return;
    const next = queued.current;
    queued.current = null;
    void run(next);
  }, [running, run]);

  // A new game where the coach has White: it opens.
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (session.game.source === "play" && session.game.moves.length === 0 && session.game.to_move === "coach") {
      void run({ board_event: { type: "coach_move" } });
    }
  }, [session, run]);

  // Moves are rated in the background, after the turn (and an imported game's, after loading):
  // the ratings come on the session's event stream.
  useEffect(() => {
    const source = new EventSource(`/api/coach/sessions/${session.id}/events`);
    const rated = (rating: Rating) => dispatch({ type: "move_rated", rating });
    source.addEventListener("move_rated", (e) => rated(JSON.parse((e as MessageEvent).data)));
    // On connecting, and reconnecting after a drop: catch up on ratings sent while not listening.
    source.addEventListener("open", () => {
      api.session(session.id).then(
        (state) => state.game.moves.forEach((move) => move.rating && rated(move.rating)),
        () => {}, // the stream's own ratings still come
      );
    });
    return () => source.close();
  }, [session.id]);

  const plies = game.moves.length;
  const shownPly = viewPly ?? plies;
  const liveTurn = toMove(game);
  // The earlier move on the board, which questions are then about; null on the live position.
  const selectedMove = shownPly > 0 ? game.moves[shownPly - 1] : undefined;
  const about =
    shownPly < plies ? (selectedMove ? moveLabel(selectedMove) : "the starting position") : null;

  // Step through the game's positions. A walkthrough has its own steps, and its own keys.
  const stepping = !walk && !lineWalk;
  const step = useCallback(
    (by: 1 | -1) => {
      const ply = Math.max(0, shownPly + by);
      setPreview(null);
      setViewPly(ply >= plies ? null : ply);
    },
    [shownPly, plies],
  );
  useEffect(() => {
    if (!stepping) return;
    function key(event: KeyboardEvent) {
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      const { target } = event;
      if (target instanceof HTMLTextAreaElement) return;
      if (target instanceof HTMLInputElement && target.type !== "checkbox") return;
      if (event.key === "ArrowLeft") step(-1);
      if (event.key === "ArrowRight") step(1);
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [stepping, step]);

  function ask(text: string) {
    setChat((c) => [...c, { role: "user", text, positions: {}, about: about ?? undefined }]);
    void run(about === null ? { text } : { text, ply: shownPly });
  }

  function playMove(uci: string, fenAfter: string): boolean {
    const live = shownPly === plies;
    // While the coach's turn is closing, the player may move on the live board (it is queued).
    if (running === "other" || (running === "turn" && !live)) return false;
    const fen = live && sent ? sent.fen : currentFen(game, shownPly);
    if (sideToMove(fen) !== game.userColor) return false;
    if (!live && !window.confirm("Play on from here? The later moves will be replaced.")) {
      return false;
    }
    const body = { board_event: { type: "move" as const, uci, ply: shownPly + 1 } };
    setSent({ ply: shownPly + 1, uci, fen: fenAfter });
    if (running) queued.current = body;
    else void run(body);
    return true;
  }

  function quizGuess(uci: string): boolean {
    if (!walk || walk.view.awaiting === null || busy) return false;
    void run({
      board_event: { type: "quiz_guess", ply: walk.data.game_ply, line_ply: walk.view.awaiting, uci },
    });
    return true;
  }

  function showChip(move: MovePreview) {
    setPreview({ fen: move.fen, arrows: [{ from: move.from, to: move.to }], highlights: [] });
  }

  function showPoint(ref: PointRef) {
    const board = chat[ref.entry]?.answer?.points[ref.point]?.board;
    if (board) setPreview({ ...board, point: ref });
  }

  function walkPoint(ref: PointRef) {
    const entry = chat[ref.entry];
    const point = entry?.answer?.points[ref.point];
    if (!entry || !point?.line) return;
    setPreview(null);
    setWalk(null);
    setLineWalk({ line: point.line, title: point.text, positions: entry.positions, index: 0 });
  }

  // What the board shows: a chip or an answer's board first, then a walkthrough (a deep analysis,
  // or a line from an answer), then the game.
  // The mode keys the board: react-chessboard keeps its own idea of who moved last, and any
  // queued premove, which a jump to another position must reset.
  let board: {
    mode: "preview" | "walk" | "line" | "history" | "live" | "over";
    fen: string;
    arrows: Arrow[];
    highlights: string[];
    lastMove: { from: string; to: string } | null;
    onMove?: (uci: string, fenAfter: string) => boolean;
  };
  const squares = (uci: string) => ({ from: uci.slice(0, 2), to: uci.slice(2, 4) });
  if (preview) {
    board = { mode: "preview", ...preview, lastMove: null };
  } else if (walk) {
    const at = boardAt(walk.data, walk.view);
    board = { mode: "walk", fen: at.fen, arrows: [], highlights: [], lastMove: at.lastMove, onMove: walk.view.awaiting !== null ? quizGuess : undefined };
  } else if (lineWalk) {
    board = { mode: "line", highlights: [], ...lineBoard(lineWalk.line, lineWalk.index) };
  } else if (shownPly < plies) {
    // An earlier position: playing from it replaces the moves after it.
    const fen = currentFen(game, shownPly);
    const last = shownPly > 0 ? game.moves[shownPly - 1] : undefined;
    const canMove = !busy && sideToMove(fen) === game.userColor;
    board = { mode: "history", fen, arrows: [], highlights: [], lastMove: last ? squares(last.uci) : null, onMove: canMove ? playMove : undefined };
  } else {
    // The live position, with the player's move ahead of the server's answer. The player's
    // pieces move during the coach's turn too: as premoves.
    const last = plies > 0 ? game.moves[plies - 1] : undefined;
    const lastUci = sent?.uci ?? last?.uci;
    board = {
      mode: game.result ? "over" : "live",
      fen: sent?.fen ?? currentFen(game),
      arrows: [],
      highlights: [],
      lastMove: lastUci ? squares(lastUci) : null,
      onMove: !game.result && running !== "other" ? playMove : undefined,
    };
  }

  return (
    <main className="game">
      <div className="board-column">
        <Board
          key={board.mode}
          fen={board.fen}
          orientation={game.userColor}
          arrows={board.arrows}
          highlights={board.highlights}
          lastMove={board.lastMove}
          onMove={board.onMove}
          premoves={board.mode === "live" && board.onMove !== undefined}
          clickToMove={clickToMove}
        />
        <div className="board-controls">
          {stepping && (
            <>
              <button type="button" aria-label="Previous move" title="Previous move (←)" disabled={shownPly === 0} onClick={() => step(-1)}>
                ←
              </button>
              <button type="button" aria-label="Next move" title="Next move (→)" disabled={shownPly >= plies} onClick={() => step(1)}>
                →
              </button>
            </>
          )}
          <label>
            <input
              type="checkbox"
              checked={clickToMove}
              onChange={(e) => {
                setClickToMove(e.target.checked);
                saveClickToMove(e.target.checked);
              }}
            />
            Click to move
          </label>
        </div>
        <div className="board-status" data-testid="board-status">
          {preview ? (
            <button type="button" onClick={() => setPreview(null)}>
              Back
            </button>
          ) : lineWalk && !walk ? (
            "The coach's line: step through it with ← and →"
          ) : game.result ? (
            `Game over: ${game.result} (${game.termination?.replace(/_/g, " ")})`
          ) : viewPly !== null && viewPly < plies ? (
            <button type="button" onClick={() => setViewPly(null)}>
              Back to the current position
            </button>
          ) : liveTurn === "coach" && !busy ? (
            <button type="button" onClick={() => void run({ board_event: { type: "coach_move" } })}>
              Coach to move: continue
            </button>
          ) : (
            status ?? (liveTurn === "user" ? "Your move" : "")
          )}
        </div>
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
      </div>

      <div className="side-column">
        {lineWalk && !walk ? (
          <LineWalkPanel
            line={lineWalk.line}
            title={lineWalk.title}
            positions={lineWalk.positions}
            index={lineWalk.index}
            other={session.game.source === "play" ? "Coach" : "Opponent"}
            onIndex={(index) => {
              setPreview(null);
              setLineWalk({ ...lineWalk, index });
            }}
            onChip={showChip}
            onClose={() => {
              setLineWalk(null);
              setPreview(null);
            }}
          />
        ) : walk ? (
          <WalkthroughPanel
            walk={walk.data}
            narration={walk.narration}
            view={walk.view}
            onView={(view) => {
              setPreview(null);
              setQuizOn(view.quiz);
              setWalk({ ...walk, view });
            }}
            onChip={showChip}
            onClose={() => {
              setWalk(null);
              setPreview(null);
            }}
          />
        ) : (
          <>
            <WinGraph pcts={userWinPcts(game)} selected={shownPly} onSelect={setViewPly} />
            <MoveList
              moves={game.moves}
              selected={shownPly}
              onSelect={(ply) => {
                setPreview(null);
                setViewPly(ply === plies ? null : ply);
              }}
              onDeepAnalysis={(ply) => {
                setPreview(null);
                setLineWalk(null);
                void run({ board_event: { type: "deep_analysis", ply } });
              }}
            />
          </>
        )}
        {busy && status && <p className="status">{status}…</p>}
        <AskBox
          entries={chat}
          busy={busy}
          shown={preview?.point ?? null}
          onChip={showChip}
          onShowBoard={showPoint}
          onWalk={walkPoint}
          about={about}
          suggestion={
            selectedMove
              ? `What would have been better than ${moveLabel(selectedMove)}?`
              : "What were the best options here?"
          }
          onLive={() => {
            setPreview(null);
            setViewPly(null);
          }}
          onAsk={ask}
        />
      </div>
    </main>
  );
}
