# Chesscoach

An AI chess coach you play against. Every move is rated as you play it, brilliant moves get a step-by-step walkthrough, and you can ask the coach questions about the game in plain language.

Stockfish does the chess and Claude does the talking. The language model never picks a move or makes up an evaluation: it explains what the engine and the tactic detectors found, and a **claim checker** verifies every move, percentage and tactic it mentions before the player sees it.

> **Status: early development.** The backend (tool layer, coach and API) is built and tested. The web client is in progress. See [Roadmap](#roadmap) for what's planned.

---

## Contents

- [Features](#features)
- [How it works](#how-it-works)
- [Tech stack](#tech-stack)
- [Repository layout](#repository-layout)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Running the tests](#running-the-tests)
- [Evaluation scripts](#evaluation-scripts)
- [API overview](#api-overview)
- [Roadmap](#roadmap)
- [Licensing notes](#licensing-notes)
- [Further documentation](#further-documentation)

---

## Features

- **Play the coach.** Pick a colour, your rating and the coach's strength (600–2400). Start from the initial position, a FEN, or a pasted PGN. Playing a move at an earlier ply replaces the later moves, so takebacks and "play on from here" both work.
- **Familiar board controls.** Hold a piece to see where it can go, or click it and then its square. Right-click to mark squares and right-drag to draw arrows. Step through the game with ← and →, choose the piece when a pawn promotes, and see at a glance which king is in check.
- **Live move ratings.** Each move, yours and the coach's, is rated as it's played: *brilliant*, *best*, *good*, *inaccuracy*, *mistake* or *blunder*. It uses Lichess's win% formula and thresholds.
- **Performance summary.** For you and the coach: how many moves got each rating, and the percentage that were correct (*brilliant*, *best* or *good*). Open it at any time; it opens by itself when the game ends.
- **Game review.** When a game ends, by checkmate, a draw or your resignation, you see:
  - a game Elo for you and the coach, as a range on the coach's own strength scale. It is a rough estimate from one game, not a Chess.com or Lichess rating;
  - accuracy, and grades from A to F for the opening, tactics, all moves and the endgame;
  - each of your inaccuracies, mistakes and blunders, with the better move on the board. Step through its line, see how your move is punished, or **Retry** and find the better move yourself;
  - a short summary by Claude: what went well, what to work on and one lesson.
- **Captured pieces and sounds.** See what each side has taken and who is ahead in material. Every move makes a sound, yours and the coach's, and so does stepping forward through moves; captures, checks and checkmate each have their own.
- **Your choice of display.** The *Settings* menu under the board turns click to move, the win% graph, the move ratings and the sounds on or off.
- **Leave and come back.** Every move is saved as it's played. Unfinished games are listed on the start page, ready to continue.
- **Deep analysis of brilliant moves.** Any brilliant move gets a walkthrough with:
  - the line that converts it;
  - the win% and material story;
  - a few key steps chosen for your level.

  Claude writes the narration. At the critical "only moves" in the line, an optional quiz asks what you would play.
- **Ask the coach.** Type a question about the game. The coach answers with the engine and board tools, as a short card: the answer in one line, up to three points (click one to see it on the board with arrows), a next step and a lesson. When a point is about what happens next, **Walk me through it** steps through the engine's line on the board, one move at a time, with a note for each move. Click an earlier move first and the question is about that move: **What was better here?** asks for the alternatives in one click.
- **Explanations that fit your level.** Explanations for beginners (under 1000), intermediate players (1000–1799) and advanced players (1800+) differ in depth and in the number of steps.
- **Human-like sparring.** The coach doesn't just play Stockfish's top move. It samples from Stockfish's five best moves, weighted by your chosen strength, and seeds the sample so games replay exactly.
- **Imported games.** A pasted PGN is rated move by move in the background, without holding up live play.

The coach stays quiet during play. It speaks only when you open a deep analysis or ask a question.

## How it works

```
Browser: React + TypeScript (Vite), react-chessboard, chess.js
   │  JSON requests; replies stream back as server-sent events
   ▼
FastAPI app (backend/app/main.py)
   ├─ api/     sessions, profile, SSE event shapes
   ├─ games/   move cycle, the coach's move picker, PGN/FEN import, background rating
   ├─ coach/   deep-analysis narration, the Ask loop, claim checker, levels, quiz, prompts
   └─ tools/   analyze_position, evaluate_move, position_features,
               detect_motifs, find_puzzles, deep_analysis
       │               │                     │                  │
  Stockfish pool   PostgreSQL            Redis              Claude API
  (N processes,    games, sessions,      tool-result cache, narration and
   1 thread each)  puzzles, LLM usage    daily LLM quota    answers
```

### The tool layer

Every chess fact comes from deterministic code behind one tool registry (`backend/app/tools/`). The registry validates arguments, applies timeouts, caches results and gives each position in a turn a numeric id.

| Tool | Returns |
|---|---|
| `analyze_position` | Top engine lines with evaluation and win% |
| `evaluate_move` | Win% before and after, classification, best move, any sacrifice, the refutation |
| `position_features` | Material, hanging pieces, pins, skewers, checks, threats |
| `detect_motifs` | Tactics along a line, named with Lichess theme names |
| `find_puzzles` | Rated puzzles from the Lichess puzzle database |
| `deep_analysis` | Verdict, sacrifice, threats, the defender's options, the best line checked ply by ply, key moments |

Engine searches are deterministic: one thread per process, the hash cleared before each search, and node and depth limits instead of time limits. That makes it safe to cache results by position.

### The claim checker

Claude writes moves as tags like `[[move:Nxe5|pos:3]]`, which the client turns into clickable chips. Before anything reaches the player, `backend/app/coach/claims.py` checks that:

- every tagged move is legal in the position it names;
- no piece move appears without a tag;
- every percentage is within 1 point of a win% a tool returned this turn;
- every tactic named is one the detectors can back, and was actually reported;
- "only move", "forced" and "best move" claims match the engine's marks for that move;
- every line the coach walks the player through follows an engine line a tool returned from that position.

A text that fails gets one repair request. If it still fails, the player sees the template text (for walkthroughs), or the answer without the parts that failed; if its one-line answer fails, a plain "I couldn't back that up". Never the unchecked text.

## Tech stack

| Layer | Technology |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy (async) + asyncpg, Alembic, Pydantic, sse-starlette |
| Chess | [Stockfish](https://stockfishchess.org/), [python-chess](https://python-chess.readthedocs.io/) |
| LLM | [Claude](https://www.anthropic.com/claude) via the Anthropic Python SDK (default model `claude-opus-5-5`) |
| Data | PostgreSQL 18, Redis 8 (via Docker Compose) |
| Frontend | React 18, TypeScript, Vite, TanStack Query, react-chessboard, chess.js |
| Testing | pytest, Vitest, Playwright |
| Tooling | [uv](https://docs.astral.sh/uv/), Ruff |

## Repository layout

```
chesscoach/
├── backend/
│   ├── app/
│   │   ├── api/          # FastAPI routes and SSE event definitions
│   │   ├── coach/        # Claude integration: narration, Ask loop, claim checker, prompts
│   │   ├── games/        # Move cycle, coach opponent, PGN import, background rating
│   │   ├── models/       # SQLAlchemy models
│   │   ├── puzzles/      # Lichess puzzle bank and importer
│   │   └── tools/        # Engine pool, motif detectors, deep analysis, tool registry
│   ├── migrations/       # Alembic migrations
│   ├── scripts/          # Demos, the puzzle importer and evaluation scripts
│   └── tests/
├── frontend/
│   ├── src/
│   │   ├── api/          # Typed API client and SSE parser
│   │   ├── components/   # Board, move list, win% chart, walkthrough panel, ask box
│   │   ├── game/         # Game state built from events
│   │   └── walkthrough/  # Deep-analysis stepper and quiz
│   └── e2e/              # Playwright browser tests
├── docker-compose.yml    # Local PostgreSQL and Redis
├── system-design.md      # Design of what is built today
└── system-design-v1.md   # The full product plan
```

## Getting started

### Prerequisites

- **Python 3.12** and [**uv**](https://docs.astral.sh/uv/getting-started/installation/) (uv can fetch Python 3.12 for you)
- **Stockfish** on your `PATH` (`brew install stockfish` on macOS, `apt install stockfish` on Debian/Ubuntu), or `STOCKFISH_PATH` set to the binary
- **Docker** with Docker Compose, for PostgreSQL and Redis
- **Node.js 18+** and npm, for the web client
- *Optional:* an [Anthropic API key](https://console.anthropic.com/), for real Claude narration and answers. Without one, the app runs with a built-in fake LLM.

### 1. Clone and start the services

```bash
git clone https://github.com/Luesh-coder/chesscoach.git
cd chesscoach
docker compose up -d          # PostgreSQL on :5432 and Redis on :6379, bound to localhost
```

### 2. Set up the backend

```bash
cd backend
uv sync --extra dev           # creates .venv and installs the app and dev tools
uv run alembic upgrade head   # creates the database schema
```

The defaults match `docker-compose.yml`, so no `.env` file is needed for local development. To change settings, copy `.env.example` to `.env`. The app doesn't load `.env` by itself: export the variables, or run commands with `uv run --env-file .env ...`.

<details>
<summary>Without uv</summary>

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
```

</details>

### 3. Run the API

With the fake LLM (no API key needed):

```bash
COACH_LLM=fake uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

With Claude:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
COACH_LLM=anthropic uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

Check that it's up: `curl http://127.0.0.1:8000/healthz`

### 4. Run the web client

In a second terminal:

```bash
cd frontend
npm install
npm run dev                   # http://127.0.0.1:5173
```

The Vite dev server forwards `/api/*` to the backend on port 8000.

### 5. (Optional) Load the Lichess puzzle bank

`find_puzzles` serves puzzles from the [Lichess puzzle database](https://database.lichess.org/#puzzles) (CC0, about 6 million puzzles). The coach doesn't use it yet, but you can load it with:

```bash
cd backend
curl -L --create-dirs -o data/lichess_db_puzzle.csv.zst https://database.lichess.org/lichess_db_puzzle.csv.zst
uv run python scripts/import_puzzles.py data/lichess_db_puzzle.csv.zst
```

The import can be stopped and re-run safely. A re-run only updates puzzles that changed.

## Configuration

All settings come from environment variables. Each one is optional and has a default.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://chesscoach:chesscoach@localhost:5432/chesscoach` | PostgreSQL connection |
| `REDIS_URL` | `redis://localhost:6379/0` | Tool-result cache and daily quota |
| `COACH_LLM` | `fake` | `fake` (no credentials) or `anthropic` (real Claude) |
| `ANTHROPIC_API_KEY` | — | Needed when `COACH_LLM=anthropic` (or sign in with `ant auth login`) |
| `COACH_MODELS` | `narration=claude-opus-5-5,ask=claude-opus-5-5,review=claude-opus-5-5` | Model for each route, as `route=model,...` |
| `COACH_EFFORT` | `medium` | Claude effort level: `low`, `medium`, `high`, `xhigh` or `max` |
| `DAILY_LLM_TURNS` | `200` | Claude calls (narrations and questions) allowed per user per day |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Allowed browser origins |
| `AUTH_MODE` | `dev` | Only `dev` for now: every request is one local user |
| `STOCKFISH_PATH` | `stockfish` | Stockfish binary name or path |
| `STOCKFISH_POOL_SIZE` | `min(6, cpu_count // 2)` | Number of Stockfish processes |
| `STOCKFISH_HASH_MB` | `64` | Hash size per process |
| `STOCKFISH_MAX_NODES` | `1500000` | Node cap per search (about 3 s on one Apple Silicon core) |
| `TEST_DATABASE_URL` | `.../chesscoach_test` | Separate database for the tests |

## Running the tests

**Backend** (from `backend/`):

```bash
uv run pytest                              # everything
uv run pytest -m "not engine and not db"   # skip tests that need Stockfish or PostgreSQL
uv run ruff check .                        # lint
```

Tests that need Stockfish (`engine`) or PostgreSQL (`db`) are skipped when it isn't available. Database tests use their own `chesscoach_test` database, which is created and migrated on the first run.

**Frontend** (from `frontend/`):

```bash
npm run lint                     # TypeScript type check
npm test                         # unit tests (Vitest)
npx playwright install chromium  # once, before the first e2e run
npm run e2e                      # Playwright browser tests against the real backend with the fake LLM
```

The e2e test starts the backend and the dev server itself if they aren't already running. It plays a Greek gift sacrifice, opens the deep analysis, takes the quiz, asks a question and takes a move back.

## Evaluation scripts

`backend/scripts/` holds tools for poking at each layer and measuring its quality:

| Script | What it does |
|---|---|
| `engine_demo.py` | Runs the engine tools on a FEN, or benchmarks the engine (`--bench`) |
| `tool_call.py` | Calls any tool through the coach's registry and prints what the model would see |
| `import_puzzles.py` | Loads or refreshes the Lichess puzzle bank |
| `eval_motifs.py` | Precision of the motif detectors against Lichess's puzzle tags |
| `eval_brilliance.py` | The "brilliant" label and `deep_analysis` on puzzles from the bank |
| `eval_opponent.py` | The coach's playing strength by self-play at several ratings |
| `eval_game_elo.py` | The win% the coach gives up per move at each strength, by self-play: the scale behind the game Elo |
| `build_openings.py` | Rebuilds the opening names from Lichess's list |
| `eval_narration.py` | Narration quality with real Claude (`--yes`, costs about $1) or the fake LLM (`--fake`) |

Examples:

```bash
uv run python scripts/tool_call.py --list
uv run python scripts/engine_demo.py "rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2" --move Qg4
uv run python scripts/eval_narration.py --fake
```

## API overview

| Request | What it does |
|---|---|
| `POST /coach/sessions` | Start a game: `{user_color, opponent_rating?, rating?, pgn? or start_fen?}` |
| `GET /coach/sessions` | Your games that have moves, the last played first (up to 20). `?unfinished=true` leaves out those with a result |
| `GET /coach/sessions/{id}` | The game, every move with its rating, and the conversation |
| `GET /coach/sessions/{id}/events` | Server-sent events for background work: move ratings (`move_rated`), for played and imported games |
| `POST /coach/sessions/{id}/messages` | Send `{board_event}` or `{text, ply?}`, where `ply` is the earlier move the question is about (0: the start). The reply streams as server-sent events and ends with `done` |
| `GET /coach/sessions/{id}/review` | A finished game's review: grades, game Elo, and the player's mistakes with better moves |
| `POST /coach/sessions/{id}/review/summary` | Claude's summary of the review, written once and then kept |
| `POST /coach/sessions/{id}/review/retry` | `{ply, uci}`: judge a second try at a mistake |
| `GET /me`, `PATCH /me/profile` | The current user and their rating |
| `GET /healthz` | Liveness check |

**Board events:** `move`, `coach_move`, `resign`, `deep_analysis` and `quiz_guess`.
**Streamed events:** `status`, `move_played`, `move_rated`, `game_over`, `rating_done`, `walkthrough`, `narration`, `text`, `quiz_result`, `error` and `done`.

`backend/app/api/events.py` defines the event shapes and `frontend/src/api/events.ts` mirrors them. Change both together.

## Roadmap

Built:

- [x] Tool layer: Stockfish pool, move evaluation, position features, motif detectors, puzzle bank, deep analysis
- [x] Games against the coach with live ratings and adjustable strength
- [x] Deep-analysis walkthroughs narrated by Claude, with a quiz
- [x] Ask the coach, with tool use and a claim checker
- [x] PGN and FEN import with background rating
- [x] Game review: better moves, grades and a game Elo

Next:

- [ ] Finish and test the web client
- [ ] An evaluation suite for the correctness of answers to questions
- [ ] Game import from Lichess and Chess.com, and a list of finished games
- [ ] A skill graph and learner model, with drills and spaced repetition
- [ ] Lessons, onboarding and a weekly training plan
- [ ] Human-like play at low ratings (Maia)
- [ ] Real accounts, multi-process deployment and a progress dashboard

## Licensing notes

The project's own license isn't decided yet. Dependencies were chosen with licensing in mind:

- **python-chess** is GPL-3.0+.
- **The motif detectors** are written from scratch. No AGPL-licensed Lichess tagger code is used; only Lichess's theme *names* are reused.
- **The Lichess puzzle database** is CC0.
- **The opening names** (`backend/app/games/openings.tsv`) come from [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings), which is CC0.
- **The client** uses react-chessboard (MIT) and chess.js (BSD-2) rather than chessground (GPL-3.0).

## Further documentation

- [`backend/README.md`](backend/README.md): backend setup, engine tools, puzzle bank, motif detectors, the move cycle and the claim checker in detail
- [`frontend/README.md`](frontend/README.md): client scripts and module overview
- [`system-design.md`](system-design.md): the design as built, including measured performance, narration quality and Claude cost estimates
- [`system-design-v1.md`](system-design-v1.md): the full product plan this project builds toward
