import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useReducer, useRef, useState } from "react";
import { ApiError, api, send, type BoardEvent } from "../api/client";
import type { Answer, AnswerLine, Narration, Rating, RetryResult, SessionState, Walkthrough } from "../api/events";
import type { MovePreview } from "../chips";
import { capturesBySide, materialLead, type Played } from "../game/captures";
import { performanceOf } from "../game/performance";
import { momentArrows } from "../game/review";
import { currentFen, gameReducer, initialGame, moveLabel, sideToMove, toMove, userWinPcts } from "../game/state";
import { loadSettings, saveSetting, type Settings } from "../settings";
import { playSound, soundFor, unlockSound } from "../sound";
import { lineBoard } from "../walkthrough/line";
import { answered, boardAt, startWalk, type WalkView } from "../walkthrough/stepper";
import { AskBox, type ChatEntry, type PointRef } from "./AskBox";
import { Board, type Arrow } from "./Board";
import { CapturedPieces } from "./CapturedPieces";
import { LineWalkPanel } from "./LineWalkPanel";
import { MomentPanel } from "./MomentPanel";
import { MoveList } from "./MoveList";
import { PerformancePanel } from "./PerformancePanel";
import { ReviewDetails, ReviewRows, type SummaryState } from "./ReviewPanel";
import { SettingsMenu } from "./SettingsMenu";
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

/** One of the review's mistakes on the board, or the player's second try at it. */
interface OpenMoment {
  index: number;
  retry: { guess: string | null; result: RetryResult | null } | null; // guess: the position after it
}

const NO_SUMMARY: Record<string, string> = {
  daily_limit: "You've used up the coach's words for today, so there is no written summary.",
};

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
  const [settings, setSettings] = useState(loadSettings);
  // Whether the summary is open, once the player has said so; until then it opens at the end.
  const [summaryOpen, setSummaryOpen] = useState<boolean | null>(null);

  const [moment, setMoment] = useState<OpenMoment | null>(null);
  // Whether a move played now makes a sound: not when turned off, nor once the player has left
  // the page (the coach's reply still comes in).
  const audible = useRef(false);
  useEffect(() => {
    audible.current = settings.sounds;
    return () => {
      audible.current = false;
    };
  }, [settings.sounds]);
  useEffect(() => {
    if (navigator.userActivation?.hasBeenActive) unlockSound();
    window.addEventListener("pointerdown", unlockSound);
    window.addEventListener("pointerup", unlockSound); // a touch only counts once lifted
    window.addEventListener("keydown", unlockSound);
    return () => {
      window.removeEventListener("pointerdown", unlockSound);
      window.removeEventListener("pointerup", unlockSound);
      window.removeEventListener("keydown", unlockSound);
    };
  }, []);
  const sound = useCallback((fenBefore: string, fenAfter: string) => {
    if (audible.current) playSound(soundFor(fenBefore, fenAfter));
  }, []);

  // Stepping forward through moves makes their sounds, but not while the key is held down: they
  // would pile up.
  const keyHeld = useRef(false);
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      keyHeld.current = event.repeat;
    };
    const release = () => {
      keyHeld.current = false;
    };
    window.addEventListener("keydown", press, true); // before the handlers that step
    window.addEventListener("keyup", release, true);
    window.addEventListener("pointerdown", release, true);
    return () => {
      window.removeEventListener("keydown", press, true);
      window.removeEventListener("keyup", release, true);
      window.removeEventListener("pointerdown", release, true);
    };
  }, []);
  const stepSound = useCallback(
    (fenBefore: string, fenAfter: string) => {
      if (!keyHeld.current) sound(fenBefore, fenAfter);
    },
    [sound],
  );

  const run = useCallback(
    async (body: Body) => {
      const type = "board_event" in body ? body.board_event.type : null;
      const turn = type === "move" || type === "coach_move";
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
              // The player's own made its sound when they played it.
              if (event.data.by !== "user") sound(event.data.fen_before, event.data.fen_after);
              setSent((s) => (s && s.ply === ply ? null : s));
              setViewPly(null);
              setPreview(null);
              setMoment(null);
              break;
            }
            case "move_rated":
              dispatch({ type: "move_rated", rating: event.data });
              break;
            case "game_over":
              dispatch({ type: "game_over", over: event.data });
              setSummaryOpen(null);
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
              if (type === "coach_move" && event.data.code === "your_turn") {
                // The coach had not finished its move when this page loaded, and has since.
                dispatch({ type: "load", session: await api.session(session.id) });
              } else {
                setError(event.data.message);
              }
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
    [session.id, quizOn, sound],
  );

  useEffect(() => {
    if (running !== null || !queued.current) return;
    const next = queued.current;
    queued.current = null;
    void run(next);
  }, [running, run]);

  // The coach is to move: it opens a new game, or the player left before it had replied.
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    if (session.game.source === "play" && session.game.to_move === "coach") {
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

  // The review of a finished game, once its last moves are rated. Playing on from an earlier move
  // makes it a different game: another key, and no review until that one is over.
  const performance = performanceOf(game.moves);
  const reviewOpen = summaryOpen ?? game.result !== null;
  const rated = performance.user.pending + performance.other.pending === 0;
  const lastMove = game.moves[plies - 1];
  const reviewed = [session.id, plies, lastMove?.uci, lastMove?.fen_before, game.result];
  const { data: review, isError: reviewFailed } = useQuery({
    queryKey: ["review", ...reviewed],
    queryFn: () => api.review(session.id),
    enabled: game.result !== null && rated && plies > 0,
    staleTime: Infinity,
    gcTime: 0,
  });
  const written = useQuery({
    queryKey: ["review-summary", ...reviewed],
    queryFn: () => api.reviewSummary(session.id),
    enabled: reviewOpen && review !== undefined && review.summary === null,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
  const summary = review?.summary ?? written.data?.summary;
  const summaryState: SummaryState = summary
    ? { kind: "ready", summary }
    : written.data || written.error
      ? { kind: "none", why: NO_SUMMARY[written.data?.reason ?? ""] ?? "The coach couldn't write a summary this time." }
      : { kind: "writing" };
  const shownMoment = moment ? review?.moments[moment.index] : undefined;

  const openMoment = useCallback(
    (index: number) => {
      const ply = review?.moments[index]?.ply;
      if (ply === undefined) return;
      setPreview(null);
      setMoment({ index, retry: null });
      setViewPly(ply === plies ? null : ply); // questions to the coach are about this move
    },
    [review, plies],
  );

  function tryMove(uci: string, fenAfter: string): boolean {
    if (!moment?.retry || moment.retry.guess || !shownMoment) return false;
    const { index } = moment;
    // Only while this try is still the one on the board.
    const update = (retry: OpenMoment["retry"]) =>
      setMoment((m) => (m?.index === index && m.retry?.guess === fenAfter ? { index, retry } : m));
    setMoment({ index, retry: { guess: fenAfter, result: null } });
    sound(shownMoment.fen, fenAfter);
    setError(null);
    api.retryMove(session.id, shownMoment.ply, uci).then(
      (result) => update({ guess: fenAfter, result }),
      (e) => {
        update({ guess: null, result: null });
        setError(e instanceof ApiError ? e.message : "The connection to the coach failed.");
      },
    );
    return true;
  }

  // Step through the game's positions. A walkthrough and the review's mistakes have their own
  // steps, and their own keys.
  const stepping = !walk && !lineWalk && !shownMoment;
  const step = useCallback(
    (by: 1 | -1) => {
      const ply = Math.max(0, shownPly + by);
      setPreview(null);
      setViewPly(ply >= plies ? null : ply);
      const move = by === 1 ? game.moves[shownPly] : undefined;
      if (move) stepSound(move.fen_before, move.fen_after);
    },
    [shownPly, plies, game.moves, stepSound],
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
    sound(fen, fenAfter);
    if (running) queued.current = body;
    else void run(body);
    return true;
  }

  function quizGuess(uci: string, fenAfter: string): boolean {
    if (!walk || walk.view.awaiting === null || busy) return false;
    sound(boardAt(walk.data, walk.view).fen, fenAfter);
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
    mode: "preview" | "walk" | "line" | "moment" | "retry" | "history" | "live" | "over";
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
  } else if (shownMoment && moment?.retry) {
    const { guess } = moment.retry;
    board = { mode: "retry", fen: guess ?? shownMoment.fen, arrows: [], highlights: [], lastMove: null, onMove: guess ? undefined : tryMove };
  } else if (shownMoment) {
    board = { mode: "moment", fen: shownMoment.fen, arrows: momentArrows(shownMoment), highlights: [], lastMove: null };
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

  // What has been taken in the position shown; nothing over a board that isn't the game's.
  const otherColor = game.userColor === "white" ? "black" : "white";
  const gameShown = board.mode !== "preview" && board.mode !== "walk" && board.mode !== "line";
  const shownMoves: Played[] = gameShown ? game.moves.slice(0, shownMoment ? shownMoment.ply - 1 : shownPly) : [];
  if (gameShown && shownPly === plies && sent) {
    shownMoves.push({ fen_before: currentFen(game), fen_after: sent.fen }); // not confirmed yet
  }
  const taken = capturesBySide(shownMoves);
  const lead = gameShown ? materialLead(shownMoment?.fen ?? board.fen, game.userColor) : 0;

  const otherName = session.game.source === "play" ? "Coach" : "Opponent";

  function change(name: keyof Settings, on: boolean) {
    setSettings((s) => ({ ...s, [name]: on }));
    saveSetting(name, on);
  }

  return (
    <main className="game">
      <div className="board-column">
        <CapturedPieces
          who={`the ${otherName.toLowerCase()}`}
          color={game.userColor}
          pieces={taken[otherColor]}
          lead={-lead}
          testId="taken-by-other"
        />
        <Board
          key={board.mode}
          fen={board.fen}
          orientation={game.userColor}
          arrows={board.arrows}
          highlights={board.highlights}
          lastMove={board.lastMove}
          onMove={board.onMove}
          premoves={board.mode === "live" && board.onMove !== undefined}
          clickToMove={settings.clickToMove}
        />
        <CapturedPieces who="you" color={otherColor} pieces={taken[game.userColor]} lead={lead} testId="taken-by-user" />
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
          {session.game.source === "play" && !game.result && game.moves.some((move) => move.by === "user") && (
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                if (window.confirm("Resign this game?")) void run({ board_event: { type: "resign" } });
              }}
            >
              Resign
            </button>
          )}
          <SettingsMenu settings={settings} onChange={change} />
        </div>
        <div className="board-status" data-testid="board-status">
          {preview ? (
            <button type="button" onClick={() => setPreview(null)}>
              Back
            </button>
          ) : lineWalk && !walk ? (
            "The coach's line: step through it with ← and →"
          ) : shownMoment ? (
            moment?.retry ? "Your turn: find a better move" : "Red: your move. Green: the better one."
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
            other={otherName}
            onIndex={(index) => {
              const { line, index: from } = lineWalk;
              if (index === from + 1) stepSound(lineBoard(line, from).fen, lineBoard(line, index).fen);
              setPreview(null);
              setLineWalk({ ...lineWalk, index });
            }}
            onChip={showChip}
            onClose={() => {
              setLineWalk(null);
              setPreview(null);
            }}
            back={shownMoment ? "Back to the mistake" : undefined}
          />
        ) : walk ? (
          <WalkthroughPanel
            walk={walk.data}
            narration={walk.narration}
            view={walk.view}
            onView={(view) => {
              if (view.index === walk.view.index + 1) {
                stepSound(boardAt(walk.data, walk.view).fen, boardAt(walk.data, view).fen);
              }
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
        ) : shownMoment && review && moment ? (
          <MomentPanel
            moment={shownMoment}
            index={moment.index}
            count={review.moments.length}
            positions={review.positions}
            retry={moment.retry && { result: moment.retry.result, checking: moment.retry.guess !== null }}
            onIndex={openMoment}
            onRetry={() => {
              setPreview(null);
              setMoment({ index: moment.index, retry: { guess: null, result: null } });
            }}
            onShow={() => setMoment({ index: moment.index, retry: null })}
            onLine={(which) => {
              const line = which === "better" ? shownMoment.better_line : shownMoment.punish_line;
              if (!line) return;
              setPreview(null);
              setLineWalk({ line, title: shownMoment.note, positions: review.positions, index: 0 });
            }}
            onChip={showChip}
            onClose={() => {
              setMoment(null);
              setPreview(null);
              setViewPly(null);
            }}
          />
        ) : (
          <>
            {settings.winGraph && <WinGraph pcts={userWinPcts(game)} selected={shownPly} onSelect={setViewPly} />}
            {(settings.ratings || game.result) && (
              <PerformancePanel
                {...performance}
                otherName={otherName}
                open={reviewOpen}
                onToggle={() => setSummaryOpen(!reviewOpen)}
                title={game.result ? "Game review" : undefined}
                rows={review && <ReviewRows review={review} />}
              >
                {reviewFailed && <p className="check">The review couldn't be loaded. Reload the page to try again.</p>}
                {review && (
                  <ReviewDetails
                    review={review}
                    summary={summaryState}
                    strength={session.game.source === "play" ? session.game.opponent_rating : null}
                    onChip={showChip}
                    onMoment={openMoment}
                  />
                )}
              </PerformancePanel>
            )}
            <MoveList
              moves={game.moves}
              selected={shownPly}
              ratings={settings.ratings}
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
