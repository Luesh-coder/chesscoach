# Chesscoach.com: system design (as built)

Status: 2026-12-14. This doc describes what is in the repo today. The plan it builds toward is `system-design-v1.md` (2026-12-12), which remains the reference for everything listed here as not built. Where the two differ, this doc describes the code, and section 12 lists the differences.

## 0. Summary

The product today is one coaching mode: a game against the coach (v1 §3, Sparring), with:

- live ratings for every move;
- a "Deep analysis" walkthrough of any brilliant move, worded by Claude;
- questions to the coach about the game.

Stockfish rates the moves and the coach's moves come from Stockfish too: the LLM never picks a move. Claude (`claude-opus-5-5`) writes two kinds of text: the narration of a deep analysis, and answers to questions. A claim checker verifies every chess fact in that text against the tool results of the same turn before the player sees it.

| v1 build step (§9) | State on 2026-12-14 |
|---|---|
| 1. Tool layer | **Built and tested.** Stockfish pool, `analyze_position`, `evaluate_move`, `position_features`, `detect_motifs` (own detectors), `find_puzzles` (full Lichess bank), plus `deep_analysis`, which v1 didn't plan |
| 2. Ask mode end to end | **Backend built and tested**, inside a game against the coach rather than as a standalone mode. The client is written but has not been installed or run |
| 3. Game import and review | **Partial.** PGN or FEN paste, rated move by move in the background. No Lichess or Chess.com import, no analysis worker, no review sessions |
| 4–7. Skills, learner model, drills, lessons, eval harness, admin, Maia, dashboards | Not started |
| Auth and a basic board | A dev user stands in for accounts. The board is in the unbuilt client |

## 1. What a player can do

1. **Start a session.** Choose a colour, your rating and the coach's strength. Start from the initial position, from a FEN, or from a pasted PGN; an imported game keeps its main line only, and its moves are rated in the background.
2. **Play.** Each move is rated as it is played: brilliant, best, good, inaccuracy, mistake or blunder. The coach replies at once with a move picked from Stockfish's candidates at the chosen strength, and that move is rated too. Playing a move at an earlier ply replaces the later moves, which is how takebacks and "play on from here" work.
3. **Deep analysis.** Any move rated brilliant, from either side, gets a button. The walkthrough opens with:
   - the line that converts the move;
   - the win% and material story;
   - a few steps chosen for your level, each with template text.

   Claude's narration then replaces the template text. At the mover's only-moves along the line, an optional quiz asks "what would you play?".
4. **Ask.** Type a question about the game. The coach answers using the engine and board tools, and can put positions with arrows and highlights on your board.

The coach is quiet during play: it speaks only when you open a deep analysis or ask a question.

## 2. Architecture

```
Browser: React + TypeScript (Vite), react-chessboard, chess.js
   │  JSON requests; replies stream as server-sent events (own parser over fetch)
   ▼
FastAPI app, one process (app/main.py)
   ├─ api/     sessions, me, SSE event shapes
   ├─ games/   move cycle, the coach's move picker, PGN/FEN import, background rating
   ├─ coach/   deep-analysis narration, Ask loop, claim checker, levels, quiz, quota, prompts
   └─ tools/   registry + analyze_position, evaluate_move, position_features,
               detect_motifs, find_puzzles, deep_analysis
       │               │                     │                  │
  Stockfish pool   Postgres 18           Redis 8            Claude API
  N processes,     games, sessions,      tool-result cache, claude-opus-5-5:
  1 thread each    puzzles, LLM usage    daily LLM quota    narration and ask
```

- **One process.** Background work (rating an imported game, warming a deep analysis) runs as asyncio tasks in the API process (`Services.tasks`), and its events go through an in-process broker (`Services.broker`). Running several processes needs a Redis-backed broker and a worker (v1 planned Arq); neither exists yet.
- **Services** (`app/services.py`) are built once per app lifespan, and tests build their own around fakes: a scripted engine and `FakeLLM`.
- **Engine budget.** The move cycle may keep at most the pool size minus one engines busy, so a deep analysis or a question always finds one free.
- **Local services:** `docker-compose.yml` runs Postgres 18 and Redis 8 on localhost only, with dev credentials.

## 3. Tool layer

Every tool is deterministic code behind one registry (`app/tools/registry.py`). The registry validates arguments with Pydantic, applies a timeout, caches results, and assigns position ids (`pos`) within a turn (`TurnContext`), so the model and the checker can refer to positions by number.

| Tool | Returns | Backed by |
|---|---|---|
| `analyze_position(fen, multipv≤5, depth≤20)` | Top lines with evaluation and win% | Stockfish pool |
| `evaluate_move(fen, move)` | Win% before and after, the drop, the classification, the best move, any sacrifice, the refutation line | Stockfish, via `judge_move` |
| `position_features(fen, move?)` | Material, hanging pieces, pins, skewers, checks, threats | python-chess only |
| `detect_motifs(fen, line)` | Tactics along a line, using Lichess theme names | Own rule-based detectors |
| `find_puzzles(themes, rating range, n)` | Rated puzzles that pass the quality filters | Lichess puzzle bank in Postgres |
| `deep_analysis(fen, move)` | Verdict, sacrifice, threat, the defender's options, the best line checked ply by ply, conversion numbers, payoff, key moments | Stockfish, motifs, `story` |

- **Engine pool** (`tools/engine/pool.py`): Stockfish 19, one thread per process. The pool size defaults to min(4, half the CPUs), with 64 MB of hash per process. Each search clears the hash and stops at a depth or at a 1.5M-node cap, never at a time limit. That makes results deterministic, which is what makes caching them by position safe. A process that fails is replaced, not reused.
- **Cache:** Redis in the app and in-memory in tests. Entries last 7 days, with keys namespaced by the engine fingerprint (Stockfish version, hash, node cap). Changing any of those starts a fresh namespace.
- **Classification:** win% on Lichess's formula, with Lichess's thresholds: 5, 10 and 15 points of drop for inaccuracy, mistake and blunder. The engine's top move is `best`.
- **Brilliant** (`tools/engine/brilliance.py`): a sound sacrifice the mover wasn't already winning without. All four conditions hold:
  - it is the best move or within 2 points of it;
  - it gives up at least 2 points of material;
  - the mover is at 50% or more afterwards;
  - the strongest other move scores under 90%.
- **`deep_analysis`** (`tools/deep/`):
  - judges the move with the same searches as `evaluate_move`, so the numbers match;
  - searches the defender's three best replies, and a "threat" (the mover moving again);
  - walks the best line for up to 16 plies, repairing or truncating it where it stops holding up;
  - tags motifs at every ply and reads the conversion, the payoff and the key moments.

  It uses every engine but one, takes a few seconds, and is cached.
- **Motif detectors** (`tools/motifs/`): our own, written from first principles; no AGPL Lichess code is used. Only themes in `CLAIMABLE_THEMES` may be named by the coach:
  - themes measured at 0.85 precision or better against Lichess tags: discovered and double check, the mates, smothered mate, sacrifice;
  - `backRankMate` and `skewer`, trusted after a hand check of their disagreements with Lichess.

  Fork, pin, hanging piece and discovered attack are detected but can't be named yet.
- **Puzzle bank:** the full Lichess dump (6.2M puzzles from 2026-12-01; 4.1M pass the quality filters), with a GIN index on themes and random sampling by `random_key`. `find_puzzles` works but isn't offered to the coach yet: drills come in v1 step 4.

## 4. Games against the coach

- **Move cycle** (`games/play.py`). The player's move is saved and streamed back. Then two things happen at the same time:
  - the move is rated with `evaluate_move`;
  - the coach picks and plays its reply, which is then rated in turn.

  One cycle runs per game at a time, under a lock per game. A rating is written only while the row still holds the same move, so a takeback can't receive a stale rating.
- **The coach's moves** (`games/opponent.py`). The coach takes Stockfish's five best moves at depth 12, then samples one. Each move is weighted by `exp(-loss / T(rating))`, where the loss is the win% it gives up, and no move is chosen above a cap for the rating. Strength runs from 600 to 2400 and defaults to the player's rating. The random choice is seeded by (game, ply), so games replay exactly.
- **Background deep analysis.** When a move is rated brilliant, `deep_analysis` starts in the background once both ratings of the cycle are in. A click that arrives before it finishes waits for that run rather than starting a second one.
- **Imported games** (`games/pgn.py`, `games/rating.py`). A PGN is capped at 100 KB and 400 plies. Comments, variations and annotation symbols (NAGs) are dropped. A few headers are kept for display, and only the Elo values are ever used. Moves are rated one at a time in the background, so an import never holds up the player's own ratings.

## 5. The coach (Claude)

### 5.1 LLM adapter (`coach/llm.py`)

- **Two routes**, both through `LLM.complete`:
  - `narration`: one structured-output request per deep analysis;
  - `ask`: the tool loop behind a question.

  `COACH_MODELS` maps each route to a model; both are `claude-opus-5-5` today.
- **Request settings:** streamed and collected with `get_final_message()`. Nothing is forwarded while it streams, because the text is checked first. Other settings:
  - adaptive thinking (Opus 5.5 can't turn it off), with `output_config.effort` from `COACH_EFFORT` (default `medium`);
  - server-side refusal fallbacks (`fallbacks: "default"`);
  - `cache_control` on the system prompt, which is byte-identical for a given task and level;
  - `eager_input_streaming` on tools.
- **History:** within a turn, assistant content goes back unchanged, thinking blocks included. Earlier questions and answers are replayed as plain text.
- **`FakeLLM`** (`COACH_LLM=fake`, the default) runs everything without credentials. Tests, the e2e smoke test and `eval_narration.py --fake` use it.
- **What Claude sees:** positions, moves, the question, and engine output. Nothing personal: PGN headers and player names are never sent.

### 5.2 Deep-analysis narration (`coach/deep.py`)

1. `deep_analysis` runs through the registry; usually it's a cache hit from the background run. The `walkthrough` event sends:
   - the line, the win% and material story, and the positions;
   - the steps for the player's level, each with template text.

   The board, the chart and the text all work before any LLM call.
2. One Claude call words those steps, returning JSON with a headline, one text per step and a takeaway. The input is the analysis trimmed to what the narration needs.
3. Each field goes through the claim checker. If any field fails, one repair request lists the problems. A field that still fails keeps its template text, which gives the status `partial`.
4. The `narration` event replaces the templates. Its `check_status` is `passed`, `repaired`, `partial` or `template`.

Narrations are shared between users and stored in `explanations`. The key covers the position, the move, the level band, who played the move ("you", "I" or "your opponent"), the prompt version, the model and the engine fingerprint. A cached narration is reused only while its position ids match and it still passes the checker. Cache hits cost no quota and no tokens.

### 5.3 Questions: the Ask loop (`coach/loop.py`)

1. Claude gets the game as moves, the current position as pos 1, and the question. It may call `analyze_position`, `evaluate_move`, `position_features`, `detect_motifs`, `deep_analysis` and `show_on_board`.
2. Tool calls in one reply run concurrently, and their results go back together. A failed call goes back as an `is_error` result.
3. A turn has at most:
   - 6 tool calls;
   - 3 boards;
   - 8 model requests;
   - 60 seconds;
   - 16k output tokens per request;
   - the last 12 messages of history.
4. The answer is checked. A failure gets one repair request; a second failure gets a plain fallback ("I couldn't back that up"), never the unchecked text. Refusals, timeouts and the daily limit each have their own fixed reply.
5. `show_on_board` calls become `ui_event`s, sent only with an answer that passed.

### 5.4 Claim checker (`coach/claims.py`)

Every coach text is checked against the tool results of its own turn. Moves are written as `[[move:SAN|pos:N]]`, which the client renders as chips that show the move on the board.

| Rule | Fails when |
|---|---|
| `bad_tag` | A tag isn't `[[move:SAN|pos:N]]` |
| `unknown_position` | `pos` wasn't returned this turn |
| `illegal_move` | The tagged move isn't legal in its position |
| `untagged_move` | A piece move, capture, promotion or castling appears without a tag. Plain pawn pushes such as "e4" can't be told from square names, so they pass |
| `unsupported_pct` | A percentage isn't within 1 point of a tool's win% |
| `unclaimable_motif` | A tactic is named that isn't in `CLAIMABLE_THEMES` |
| `unreported_motif` | A trusted tactic is named that no tool reported this turn |
| `only_move`, `best_move` | "Only move", "forced" or "best move" doesn't match the tools' marks for the nearest tagged move |

### 5.5 Levels (`coach/levels.py`, `coach/prompts/`)

- **Level** comes from the profile's rating, else the imported PGN's Elo, else 1200. Bands:

  | Band | Rating | Steps at most | What the steps cover |
  |---|---|---|---|
  | Beginner | under 1000 | 3 | The sacrifice, the defence and the payoff |
  | Intermediate | 1000 to 1799 | 5 | Also the threat, the tactics, and the first only-move after the sacrifice |
  | Advanced | 1800 and up | 8 | Every key moment |

  The per-skill learner model replaces this in v1 step 4.
- **The server picks the steps; Claude only words them.** A tactic that can't be named is still shown as what it does ("the knight on d5 attacks the king and the queen").
- **Prompts:** versioned markdown, assembled as persona + level + task. `PROMPT_VERSION` is stored with every answer and is part of the narration cache key.
- **The quiz** (`coach/quiz.py`) uses no LLM. A wrong guess is rated with `evaluate_move`, so the reply can say how much worse it is.

### 5.6 Limits and records

- **Daily limit:** `DAILY_LLM_TURNS` (default 200) per user per day, counted in Redis. Narrations that call Claude and questions count; moves and cache hits don't.
- **`coach_messages`** keeps each session's board events, tool calls with their results, answers with their check status and details, the prompt version and the model, so any turn can be replayed.
- **`llm_usage`** keeps one row per request:
  - the route and the model;
  - input, output, cache-read and cache-write tokens;
  - the cost in dollars;
  - the latency, the stop reason, and the request id.

## 6. API and events

| Request | What it does |
|---|---|
| `POST /coach/sessions` | Start a game: `{user_color, opponent_rating?, rating?, pgn? or start_fen?}` |
| `GET /coach/sessions/{id}` | The game, every move with its rating, and the conversation |
| `GET /coach/sessions/{id}/events` | SSE while an imported game is rated |
| `POST /coach/sessions/{id}/messages` | `{board_event}` or `{text}`; the reply streams as SSE and ends with `done` |
| `GET /me`, `PATCH /me/profile` | The user and their rating |
| `GET /healthz` | Liveness |

- **Board events:**
  - `move {uci, ply?}`
  - `coach_move {ply?}`
  - `deep_analysis {ply}`
  - `quiz_guess {ply, line_ply, uci}`
- **SSE events:** `status`, `move_played`, `move_rated`, `game_over`, `rating_done`, `walkthrough`, `narration`, `text`, `ui_event`, `quiz_result`, `error`, `done`.
- **Shared definitions:** `app/api/events.py` defines the shapes, and `frontend/src/api/events.ts` mirrors them. Change both together.

## 7. Data model

Two Alembic migrations: `0001_puzzles` and `0002_coach_sessions_and_games`.

| Table | Holds |
|---|---|
| `users` | One dev user while `AUTH_MODE=dev` |
| `learner_profiles` | `rating_est` and `rating_source` (`self` or `pgn`). The v1 fields (goals, minutes per day, onboarding) come later |
| `puzzles` | The Lichess bank: id, FEN, moves, rating, deviation, popularity, plays, themes (GIN), opening tags, game URL, `random_key` |
| `games` | Start FEN, source (`play` or `pgn`), user colour, the coach's strength, result, a few PGN headers (never sent to the LLM) |
| `game_moves` | One row per ply: move, mover (`user`, `coach`, `opponent`), FEN before, classification, win% before and after, `evaluate_move`'s full output, engine fingerprint |
| `coach_sessions` | Mode (`sparring` only), game, state, status |
| `coach_messages` | Role, kind (`text`, `board_event`, `narration`, `tool_call`), content, data, tool name, arguments and result, UI events, check status and details, prompt version, model |
| `explanations` | Shared generated text keyed by everything it depends on (deep narrations so far) |
| `llm_usage` | One row per Claude request (section 5.6) |

v1 tables not built yet: `linked_accounts`, `skills`, `learner_skills`, `skill_evidence`, `review_items`, `coach_notes`, `training_plans`, `puzzle_attempts`. v1's `moves`, `analyses` and `move_evals` became `games` and `game_moves`.

## 8. Client (`frontend/`)

- **Stack:** Vite, React 18, TypeScript and TanStack Query. The board is react-chessboard (MIT) with chess.js (BSD-2), not chessground (GPL-3.0), to keep the licences permissive.
- **Modules:**
  - `api/`: a typed client and its own SSE parser over `fetch`;
  - `game/state.ts`: the game as events build it;
  - `walkthrough/stepper.ts`: stepping through a deep analysis, and the quiz;
  - `chips.ts`: move tags become chips;
  - components: the board, move list, win% chart and graph, walkthrough panel, ask box and new-session form.
- **Checks:**
  - `npm run lint`: a TypeScript type check;
  - `npm test`: Vitest unit tests;
  - `npm run e2e`: a Playwright smoke test. It plays a Greek gift, opens the deep analysis, takes the quiz, asks a question and takes a move back, against the backend with `COACH_LLM=fake`.
- **Promotions** always make a queen.
- **State:** written, but never installed, built or run. Node is now installed; `npm install` and `npx playwright install chromium` haven't been run.

## 9. Cost of Claude Opus 5.5

### 9.1 Prices

Checked against Anthropic's price list on 2026-12-14. `PRICES` in `coach/llm.py` matches it, so `llm_usage.cost_usd` is right for these models.

| Per million tokens | Input | Output | 5-min cache write | Cache read | Batch input / output |
|---|---|---|---|---|---|
| Claude Opus 5.5 (in use) | $4 | $20 | $5 | $0.20 | $2 / $10 |
| Claude Sonnet 5.5 | $2 | $10 | $2.50 | $0.10 | $1 / $5 |
| Claude Haiku 5.5 (prompts up to 100k) | $0.10 | $0.50 | $0.125 | $0.01 | $0.05 / $0.25 |

- Thinking tokens are billed as output.
- Any request with tools carries a 286-token tool-use system prompt.
- The minimum cacheable prefix on Opus 5.5 is 512 tokens. Both of the app's system prompts are above it, so the existing `cache_control` marker works.

### 9.2 Where the app calls Claude

Only two places do. Ratings, the coach's moves, walkthroughs, quizzes and imports cost nothing in tokens.

| Call | Claude requests | When |
|---|---|---|
| Narration | 1, plus 1 if a repair is needed; 0 on a cache hit | A click on Deep analysis for a move with no cached narration |
| Ask turn | 1 to 8: one per round of tool calls, plus the answer, plus a possible repair | Every question |

### 9.3 Request sizes, measured

On 2026-12-14, real requests were built with Stockfish for the 7 brilliant fixtures at all 3 levels (21 narrations), plus a sample Ask turn 20 plies into a game. Their characters were counted and converted at about 2.7 characters per token for prose and 2.2 for JSON, an estimate for the Opus 5.5 tokenizer (allow ±20%). Exact counts would have come from the free `count_tokens` endpoint, but it refused: the Console organization has no API credits.

| Part of the request | Characters | Est. tokens |
|---|---|---|
| Narration system prompt (persona + level + task) | ~3,900 | ~1,440 |
| Narration input (the trimmed analysis, JSON) | 2,780–6,900, mean 4,340 | 1,260–3,140, mean ~1,970 |
| Structured-output schema | n/a | ~150 (assumed) |
| **Narration request in total** | | **~3,560** |
| Ask tool definitions (6 tools), plus the tool-use prompt | 7,640 | ~3,760 |
| Ask system prompt | ~2,570 | ~940 |
| **Ask cached prefix (tools + system)** | | **~4,700** |
| The game (20 plies) and the question | ~390 | ~140 |
| Tool result: `analyze_position` / `evaluate_move` / `position_features` | 677 / 905 / 1,592 | ~310 / ~410 / ~720 |
| Tool result: `detect_motifs` / `deep_analysis` | 175 / 4,778 | ~80 / ~2,170 |

The narration figures below are measured: three eval runs on 2026-12-16 (section 10) logged the real cost of 85 requests. Backing the estimated input out of a one-request narration's cost leaves about 650–800 output tokens (JSON plus thinking at `medium` effort).

Ask output isn't measured yet. The Ask estimates assume about 1,800 output tokens over three requests. Narrations came in below their own assumption (1,100), so these may be high too.

### 9.4 Cost per call

| Call | Cost |
|---|---|
| Narration, first draft passes (measured, 18 runs) | $0.030 on average ($0.020–0.044) |
| Narration that needs its repair (measured, 3 runs) | $0.058 on average ($0.053–0.067) |
| **Narration, as measured** (prompt v3, 14% needing repair) | **$0.034** |
| Narration in earlier runs: prompt v1 (62% repaired), v2 (29%) | $0.046, $0.039 |
| Narration served from the cache | $0 |
| Ask, light: one tool call, 2 requests | ~$0.033 |
| **Ask, typical:** three tool calls, 3 requests | **~$0.064** |
| Ask, heavy: `deep_analysis` plus a repair, 5 requests | ~$0.15 |
| Ask, the most the limits allow: 8 requests | ~$0.43 |

- **Cold cache:** the first Ask request in 5 minutes for a level band writes the ~4,700-token prefix to the cache, which adds about $0.02 to that turn.
- **Where an Ask turn's money goes:** in a typical turn, output (mostly thinking) is ~57% of the cost, and the uncached part of the conversation ~38%.

### 9.5 Cost per player per month

| Player | Games | Deep analyses | Questions | Est. cost |
|---|---|---|---|---|
| Light | 8 | 8 | 8 | ~$0.80 |
| Regular | 20 | 20 | 60 | ~$4.50 |
| Heavy | 60 | 120 | 360 | ~$27 |
| At the daily limit every day | | | 6,000 turns | $210–900 |

- **Questions dominate:** about 85% of a regular player's cost.
- **Narration cache:** it pays off for positions many players reach, such as famous games and puzzle starts. In live games most positions are new, so these figures assume it misses.
- **At scale:** a thousand regular players cost about $4,500 a month.

### 9.6 Development and evaluation costs

| Item | Cost |
|---|---|
| Unit tests, e2e smoke test, `eval_narration.py --fake` | $0 (`FakeLLM`) |
| `count_tokens` | $0, but it needs a credit balance |
| Narration eval (`eval_narration.py --yes`): 21 narrations | $0.96, $0.81 and $0.72 for the three runs of 2026-12-16 |
| A future Ask correctness suite (~200 positions, v1 §8) | ~$13 per run at typical turns, ~$30 at heavy ones |

**Credits:** the Console organization was funded on 2026-12-16. Calls need a positive balance, `count_tokens` included even though it's free; with none, they fail with "credit balance is too low".

### 9.7 Risks

- **The daily limit counts turns, not dollars.** 200 turns a day allows $210–900 a month per player.
- **Ask turns get dearer with every request.** Only the tools and the system prompt are cached; tool results and thinking are re-sent at full price on each later request of the turn.
- **Unpriced fallback models.** A request answered by a refusal fallback on a model missing from `PRICES` is logged at $0. The usage row still records which model served it.
- **Ask costs are unmeasured.** Narration costs are measured. Until an Ask eval exists, treat the Ask figures as ±50%.
- **Repairs cost money and time.** Each adds a second request, roughly $0.03 and 7 s. With prompt v3, 3 narrations in 21 need one, each for a real rule break (section 10).

### 9.8 Levers, cheapest to try first

1. **Automatic caching of the turn's conversation in the Ask loop.** Add the top-level `cache_control` and keep the system marker. A typical turn drops from $0.064 to $0.056 (−12%), a heavy one from $0.15 to $0.10 (−30%), with no change in quality. It is a few lines in `AnthropicLLM.complete`.
2. **A dollar budget per player per day**, read from `llm_usage.cost_usd`, or a lower `DAILY_LLM_TURNS`. This caps the worst case rather than lowering the typical cost (v1 decision 5).
3. **Lower effort.** Thinking is most of the output, and output is most of the cost. Try `COACH_EFFORT=low`, ideally per route (a small settings change), and compare check pass rates, repairs and fallbacks before keeping it.
4. **Another model per route.** `COACH_MODELS` already supports it: Sonnet 5.5 halves every figure, and Haiku 5.5 costs 1/40. Whether either holds quality is a product decision, to make after the narration eval compares check pass rates and the narrations side by side.
5. **The Batch API (−50%)** for text generated ahead of time, such as curated lesson text (v1 §4.5). It can't serve clicks.

These would change little or nothing: the tool definitions and system prompts are already cached after the first request; and fast mode only buys speed, at twice the price.

## 10. Measured performance and quality

Live runs with real Stockfish on an Apple Silicon Mac, 2026-12-14:

| Step | Before the latest fixes | Now |
|---|---|---|
| Your move rated | 2.0 s | 0.7 s |
| The coach's move rated (its reply appears at once) | 5.4 s | 2.7 s |
| Deep-analysis click soon after the move | 22 s | 5.0 s |

The gains came from two fixes:

- the background deep analysis now starts after both ratings are in;
- an early click waits for that run instead of starting a second one.

The coach's rating misses the 2 s target (p50) because every rating search uses the same 1.5M-node cap.

- **Engine speed:** about 450–530k nodes/s per core for Stockfish 19 here, so the 1.5M-node cap is about 3 s. Depth 22 took 4–9 s, hence the limit of 20. Production CPUs will differ: re-run `scripts/engine_demo.py --bench` there.
- **The coach's strength** (`scripts/eval_opponent.py`, self-play):
  - the setting scales: at 800 the coach gives up 2.2 win% per move on average, at 2000 only 0.7;
  - but the 800 setting blunders on only 2% of moves, because it only picks from Stockfish's top 5. That is stronger than a real 800 player. Maia should fix it (section 13).
- **Motif precision** (`scripts/eval_motifs.py`, against Lichess tags on the full bank):
  - discovered check 0.89; smothered mate 0.99; double check and the mates 0.99–1.0; sacrifice 0.90, at recall 0.99;
  - below the 0.85 bar: fork 0.77, pin 0.76, discovered attack 0.57, hanging piece 0.37. These are lower bounds, because Lichess tags only a puzzle's main idea.
- **Narration quality** (`scripts/eval_narration.py --yes`: 7 brilliant moves × 3 levels on Opus 5.5 at `medium` effort, three runs on 2026-12-16):

  | Measure | Run 1 (prompt v1) | Run 2 (checker fixes, prompt v2) | Run 3 (prompt v3) |
  |---|---|---|---|
  | First draft passed | 8 of 21 | 15 of 21 | **18 of 21** |
  | Passed after its repair | 12 of 21 | 6 of 21 | 3 of 21 |
  | Partial (one field kept its template) | 1 of 21 | 0 of 21 | 0 of 21 |
  | Fell back to templates entirely | 0 of 21 | 0 of 21 | 0 of 21 |
  | Latency, p50 / p95 | 12.7 s / 20.5 s | 11.3 s / 24.5 s | 11.7 s / 16.7 s |
  | Median latency, one request / two | 10.4 s / 15.1 s | 8.9 s / 18.4 s | 9.7 s / 16.7 s |
  | Cost | $0.96; $0.046 per narration | $0.81; $0.039 per narration | $0.72; **$0.034 per narration** |

  **Run 1** failed 19 checks in first drafts: 16 `only_move`, 2 `best_move` and 1 `illegal_move`. Only 2 of its 13 repairs were for real problems:

  - one move tagged with the wrong position;
  - one claim the tools can't back: "taking the queen is forced", about the defender's reply, which the tools don't mark.

  The rest were the checker's false alarms:

  - **The claim landed on the wrong move.** Claude wrote "It is the only move: the strongest alternative, Nd5, drops you to 42.2%", which is true of the brilliant move: the tools mark it as an only move. The checker took the claim to be about the nearest tagged move, the alternative.
  - **"The next best move" was read as a "best move" claim.**

  **The fixes between runs 1 and 2:**

  - `coach/claims.py` matches a claim first to a move tagged in its own clause.
  - In a narration, "it/this is the only/best move" with no tag in its clause is about that part's move: the analysed move for the headline and takeaway, that ply's move for a step. Negations, "forced", "only reply" and the other side's moves stay strict.
  - "Next/second best move" is no longer a claim.
  - The persona asks Claude to tag the move it calls only or best in the same clause. The narration prompt says the defender's replies carry no only-move marks. `PROMPT_VERSION` became 2.

  **Run 2** had no false alarms. Its 13 first-draft failures were real rule breaks, and all six narrations with failures passed after their repair:

  - **11 `untagged_move`:** moves in side variations written without a tag, 10 of them at the advanced level, whose prompt allows full variations;
  - **1 `illegal_move`:** a move tagged with the wrong position;
  - **1 `unreported_motif`:** "mate" in a takeaway's general advice, for a line without mate.

  In run 2 no beginner narration needed a repair, and 4 of 7 advanced ones did. Those made up the slow tail, so p95 rose even though p50 fell.

  **Between runs 2 and 3:** the advanced level's prompt said "Full variations are fine". It now limits them to moves played from positions with an id: a defence or an alternative usually has an id for its first move only, so what follows is described in words. That is prompt v3, shared by narrations and Ask answers at that level.

  **Run 3** had no untagged moves, against 11 in run 2. Advanced narrations needed 2 repairs instead of 4, and cost $0.041 each instead of $0.050. Its three first-draft failures were real rule breaks, and the repair fixed each:

  - **`illegal_move`:** `Qd6` tagged with the wrong position. It is the same move in the same case as in run 2, so it may be worth a look.
  - **`unclaimable_motif`:** "discovered attack", which the detectors can't back.
  - **`only_move`:** a general claim in a takeaway's advice ("that is when the sacrifice is the only move that wins"), with no move to check it against.

  First drafts cost a little more than in run 2 ($0.030 against $0.027). One run of 21 can't separate that from noise.

  Run 3's narrations are in `backend/data/eval_narration.json`, run 2's in `eval_narration_prompt2.json` and run 1's in `eval_narration_prompt1.json`.

## 11. Tests and evals

- **Backend:** `uv run pytest`. Tests that need Stockfish (`engine`) or Postgres (`db`) are marked and skipped when it is missing. Database tests use a separate `chesscoach_test` database.
- **Scripts** (`backend/scripts/`):

  | Script | Does |
  |---|---|
  | `engine_demo.py` | Runs a tool, or benchmarks the engine |
  | `tool_call.py` | Calls any tool through the coach's registry |
  | `import_puzzles.py` | Loads or refreshes the Lichess bank |
  | `eval_motifs.py` | Detectors against Lichess tags |
  | `eval_brilliance.py` | The brilliant label and `deep_analysis` on the bank |
  | `eval_opponent.py` | The coach's strength by self-play |
  | `eval_narration.py` | Narration quality with real Claude (`--yes`, ~$1) or the fake (`--fake`) |

- **Client:** type check, Vitest and a Playwright smoke test (section 8). None of them has run yet.

## 12. Differences from v1

- **The entry point is a game against the coach (Sparring), not standalone Ask mode.** Ask is a chat inside the game. Deep analysis of brilliant moves is new: v1 didn't plan it.
- **One model for both routes.** Routing is configurable through `COACH_MODELS` but unused.
- **Fewer tools for now.** Not built: `human_moves` (Maia), `get_learner_summary`, `find_examples`, `get_key_moments`, `opening_stats`, `tablebase`, `start_activity` and `record_observation`. `find_puzzles` exists but isn't offered to the coach.
- **Licensing decision 2, motif half, was decided on 2026-12-13:** our own detectors, no AGPL tagger. Naming a tactic is limited to `CLAIMABLE_THEMES`.
- **The claim checker also checks percentages and motif names**, beyond v1's rules. Plain pawn pushes aren't flagged.
- **Check statuses** are `passed`, `repaired`, `partial` (narration only) and `template`, rather than v1's `passed`, `repaired` and `fallback`.
- **Intermediate players also see the step that wins the material**, in plain words, even when the tactic can't be named.
- **Cached narrations are stored separately for "you", "I" and "your opponent"**, rather than filling the name in when sending.
- **Background work runs in the API process**, not in an Arq worker. Auth is a dev user.
- **The client** uses its own SSE parser rather than `@microsoft/fetch-event-source`. `npm run lint` is a type check rather than ESLint, and promotions always make a queen.
- **Data model:** `games` and `game_moves` take the place of v1's `moves`, `analyses` and `move_evals`. `coach_messages` gains `kind`, `data` and `check_details`. `llm_usage` gains `route`, cache tokens and `details`.

## 13. Not built yet

**Next, to finish build step 2:**

- run the client for the first time (`npm install`, `npx playwright install chromium`, then the type check, unit tests and e2e test);
- add an Ask correctness eval (v1 §8.1).

**Build steps 3 to 7:**

- Lichess and Chess.com import, and the analysis worker with key moments tagged by skill;
- review sessions;
- the skill graph, the learner model (Glicko-2 per skill), drills with the hint ladder, FSRS reviews;
- lessons, onboarding, the weekly plan;
- the eval harness in CI, admin pages, a cost dashboard;
- Maia for human-like play and for `human_moves`;
- the progress dashboard.

**Platform:**

- real accounts;
- running several processes (a Redis-backed event broker and a worker);
- deployment, re-benchmarking the node cap on the target CPUs.

## 14. Open decisions

1. **Live rating speed.** The coach's move is rated in 2.7 s, against a 2 s target. A lower node cap for live ratings would close the gap, at some cost in accuracy. A new cap also starts a new cache namespace.
2. **LLM budget per player:** a dollar budget or a turn limit, the number, and whether there are free and paid tiers (v1 decision 5; section 9.7).
3. **Model and effort per route**, after the narration eval and an Ask eval: section 9.8, levers 3 and 4.
4. **Human-like play:** Maia-2 (MIT) or Maia-3, whose licence reports conflict. This is the open half of v1 decision 2, and it also decides how weak the low settings can play.
5. **Still open from v1:** decisions 1 (play vs bot and assisted mode), 3 (accounts), 4 (curriculum), 6 (positional content) and 7 (later platforms).
