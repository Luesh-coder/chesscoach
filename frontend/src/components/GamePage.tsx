import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { ApiError, send, type BoardEvent } from "../api/client";
import type { Narration, SessionState, ShowOnBoard, Walkthrough } from "../api/events";
import type { MovePreview } from "../chips";
import { currentFen, gameReducer, initialGame, sideToMove, toMove, userWinPcts } from "../game/state";
import { answered, boardAt, startWalk, type WalkView } from "../walkthrough/stepper";
import { AskBox, type ChatEntry } from "./AskBox";
import { Board, type Arrow } from "./Board";
import { MoveList } from "./MoveList";
import { WalkthroughPanel } from "./WalkthroughPanel";
import { WinGraph } from "./WinGraph";

interface Preview {
  fen: string;
  arrows: Arrow[];
  highlights: string[];
}

interface Walk {
  data: Walkthrough;
  narration: Narration | null;
  view: WalkView;
}

function chatFrom(session: SessionState): ChatEntry[] {
  return session.messages
    .filter((m) => m.kind === "text" && m.content)
    .map((m) => ({
      role: m.role,
      text: m.content!,
      positions: (m.data?.positions as Record<string, string> | undefined) ?? {},
    }));
}

export function GamePage({ session }: { session: SessionState }) {
  const [game, dispatch] = useReducer(gameReducer, session, initialGame);
  const [viewPly, setViewPly] = useState<number | null>(null); // null: the live position
  const [preview, setPreview] = useState<Preview | null>(null);
  const [walk, setWalk] = useState<Walk | null>(null);
  const [quizOn, setQuizOn] = useState(false);
  const [chat, setChat] = useState<ChatEntry[]>(() => chatFrom(session));
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);

  const run = useCallback(
    async (body: { text: string } | { board_event: BoardEvent }) => {
      setBusy(true);
      setError(null);
      const boards: ShowOnBoard[] = [];
      try {
        for await (const event of send(session.id, body)) {
          switch (event.event) {
            case "status":
              setStatus(event.data.text);
              break;
            case "move_played":
              dispatch({ type: "move_played", move: event.data });
              setViewPly(null);
              setPreview(null);
              break;
            case "move_rated":
              dispatch({ type: "move_rated", rating: event.data });
              break;
            case "game_over":
              dispatch({ type: "game_over", over: event.data });
              break;
            case "walkthrough":
              setWalk({ data: event.data, narration: null, view: startWalk(quizOn) });
              break;
            case "narration":
              setWalk((w) => (w ? { ...w, narration: event.data } : w));
              break;
            case "quiz_result":
              setWalk((w) => (w ? { ...w, view: answered(w.view, event.data) } : w));
              break;
            case "ui_event":
              boards.push(event.data);
              break;
            case "text":
              setChat((c) => [...c, { role: "assistant", text: event.data.text, positions: event.data.positions }]);
              if (boards.length) {
                const board = boards[boards.length - 1]!;
                setPreview({ fen: board.fen, arrows: board.arrows, highlights: board.highlights });
              }
              break;
            case "error":
              setError(event.data.message);
              break;
          }
        }
      } catch (e) {
        setError(e instanceof ApiError ? e.message : "The connection to the coach failed.");
      } finally {
        setBusy(false);
        setStatus(null);
      }
    },
    [session.id, quizOn],
  );

  // A new game where the coach has White: it opens.
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (session.game.source === "play" && session.game.moves.length === 0 && session.game.to_move === "coach") {
      void run({ board_event: { type: "coach_move" } });
    }
  }, [session, run]);

  // An imported game is rated in the background: follow along.
  useEffect(() => {
    if (!session.game.moves.some((m) => !m.rating)) return;
    const source = new EventSource(`/api/coach/sessions/${session.id}/events`);
    source.addEventListener("move_rated", (e) => dispatch({ type: "move_rated", rating: JSON.parse((e as MessageEvent).data) }));
    source.addEventListener("rating_done", () => source.close());
    return () => source.close();
  }, [session]);

  const plies = game.moves.length;
  const shownPly = viewPly ?? plies;
  const liveTurn = toMove(game);

  function playMove(uci: string): boolean {
    if (busy) return false;
    const fen = currentFen(game, shownPly);
    if (sideToMove(fen) !== game.userColor) return false;
    if (shownPly < plies && !window.confirm("Play on from here? The later moves will be replaced.")) {
      return false;
    }
    void run({ board_event: { type: "move", uci, ply: shownPly + 1 } });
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

  // What the board shows: a chip or coach board first, then the walkthrough, then the game.
  let board: { fen: string; arrows: Arrow[]; highlights: string[]; lastMove: { from: string; to: string } | null; onMove?: (uci: string) => boolean };
  if (preview) {
    board = { ...preview, lastMove: null };
  } else if (walk) {
    const at = boardAt(walk.data, walk.view);
    board = { fen: at.fen, arrows: [], highlights: [], lastMove: at.lastMove, onMove: walk.view.awaiting !== null ? quizGuess : undefined };
  } else {
    const fen = currentFen(game, shownPly);
    const last = shownPly > 0 ? game.moves[shownPly - 1] : undefined;
    // Your move, live or from an earlier position (which replaces the moves after it).
    const canMove = !busy && sideToMove(fen) === game.userColor && (shownPly < plies || !game.result);
    board = {
      fen,
      arrows: [],
      highlights: [],
      lastMove: last ? { from: last.uci.slice(0, 2), to: last.uci.slice(2, 4) } : null,
      onMove: canMove ? playMove : undefined,
    };
  }

  return (
    <main className="game">
      <div className="board-column">
        <Board
          fen={board.fen}
          orientation={game.userColor}
          arrows={board.arrows}
          highlights={board.highlights}
          lastMove={board.lastMove}
          onMove={board.onMove}
        />
        <div className="board-status" data-testid="board-status">
          {preview ? (
            <button type="button" onClick={() => setPreview(null)}>
              Back
            </button>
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
        {walk ? (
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
                void run({ board_event: { type: "deep_analysis", ply } });
              }}
            />
          </>
        )}
        {busy && status && <p className="status">{status}…</p>}
        <AskBox
          entries={chat}
          busy={busy}
          onChip={showChip}
          onAsk={(text) => {
            setChat((c) => [...c, { role: "user", text, positions: {} }]);
            void run({ text });
          }}
        />
      </div>
    </main>
  );
}
