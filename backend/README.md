# Chesscoach backend

Tool layer, coach agent and API for Chesscoach.com. Design: `system-design-v1.md` in the repo root.

## Setup

Needs Python 3.12 (pinned in `.python-version`) and [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv sync --extra dev   # creates .venv, fetches Python 3.12 if missing, installs app/ in editable mode
```

Without uv:

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

## Tests

```bash
uv run pytest                            # everything
uv run pytest -m "not engine and not db" # skip tests that need Stockfish or Postgres
```

Engine tests need `stockfish` on your PATH (`brew install stockfish` on macOS), or `STOCKFISH_PATH`
pointing at the binary. Database tests need the Postgres from `docker compose up -d`. They use a
separate `chesscoach_test` database (`TEST_DATABASE_URL`), created and migrated on first run. Tests
whose dependency is missing are skipped.

## Database

Schema changes go through Alembic migrations in `migrations/versions/`. The URL is `DATABASE_URL`.

```bash
uv run alembic upgrade head                                # create or update the schema
uv run alembic revision --autogenerate -m "add sessions"   # after changing app/models/
uv run alembic check                                       # models and migrations agree?
```

## Engine tools

`app/tools/engine/` holds the Stockfish pool and the `analyze_position` and `evaluate_move` tools.
Settings are the `STOCKFISH_*` variables in `.env.example`. To try the tools:

```bash
uv run python scripts/engine_demo.py "rnbqkbnr/ppp1pppp/8/3p4/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2" --move Qg4
uv run python scripts/engine_demo.py "<FEN>" --repeat 2 --cache redis   # second run comes from Redis
uv run python scripts/engine_demo.py --bench                           # timings for tuning STOCKFISH_MAX_NODES
```

Engine results are deterministic (one thread per process, hash cleared per search, node and depth
limits but no time limit), which is what makes caching them safe. Cache keys are namespaced by the
Stockfish version, hash size and node cap.

## Tools from the command line

`scripts/tool_call.py` calls any tool through the same registry the coach uses, and prints what the
model would see:

```bash
uv run python scripts/tool_call.py --list
uv run python scripts/tool_call.py position_features '{"fen": "<FEN>", "move": "Qg4"}'
uv run python scripts/tool_call.py detect_motifs '{"fen": "<FEN>", "line": ["Nc7+", "Kd7", "Nxa8"]}'
uv run python scripts/tool_call.py find_puzzles '{"themes": ["fork"], "rating_min": 1200, "rating_max": 1400}'
uv run python scripts/tool_call.py deep_analysis '{"fen": "<FEN>", "move": "Qxe7+"}'
```

## Puzzle bank

`find_puzzles` serves puzzles from the [Lichess puzzle database](https://database.lichess.org/#puzzles)
(CC0, about 6.2M puzzles, refreshed monthly). To load it, or refresh it from a newer dump:

```bash
curl -L --create-dirs -o data/lichess_db_puzzle.csv.zst https://database.lichess.org/lichess_db_puzzle.csv.zst
uv run alembic upgrade head
uv run python scripts/import_puzzles.py data/lichess_db_puzzle.csv.zst
```

The import can be stopped and re-run: rows go in committed batches, and a re-run only touches
puzzles whose rating, play count or tags changed. `find_puzzles` only serves puzzles that pass the
quality filters in `app/puzzles/bank.py` (popularity, number of plays, rating deviation).

## Motif detectors

`detect_motifs` names tactics in a line of moves using our own rule-based detectors in
`app/tools/motifs/detectors.py` (no Lichess tagger code: that is AGPL). Theme names are Lichess's,
so motifs, puzzles and skills share one vocabulary. To measure the detectors against Lichess's tags
on the imported bank:

```bash
uv run python scripts/eval_motifs.py --per-theme 500 --examples 3
```

Only themes with precision of at least 0.85 go in `CLAIMABLE_THEMES`
(`app/tools/motifs/__init__.py`), the set the claim checker trusts. Lichess tags only a puzzle's
main idea, so measured precision is a lower bound. A theme below the bar is added to
`HAND_CHECKED_THEMES` (and so to `CLAIMABLE_THEMES`) when a hand check of its disagreements finds
them to be real motifs: `backRankMate` and `skewer`, with the counts in the module.

## Brilliant moves and deep analysis

`evaluate_move` rates a move **brilliant** when it is a sound sacrifice the player wasn't already
winning without (`app/tools/engine/brilliance.py`):

- it is the engine's best move, or within 2 points of win%;
- it sacrifices at least 2 points: the move offers it, or the engine's best reply takes it
  (`features.find_sacrifice`);
- the player is at least equal afterwards (win% >= 50);
- the strongest other move scores under 90%.

`evaluate_move` and `deep_analysis` share `judge_move` (`app/tools/engine/judge.py`), so both
report the same numbers for the same move.

`deep_analysis` (`app/tools/deep/`) explains a good move in one call:

- the verdict;
- the sacrifice, and what the move threatens;
- the opponent's best replies, including whether each takes the sacrifice;
- the best line, checked ply by ply.

For every ply it reports win%, material and the motifs. It also gives the conversion numbers,
the payoff and ordered key moments.

Along the engine's own line, win% barely moves. The swing shows against the alternatives, so the
conversion compares the move with the strongest other move and with the opponent's choices.

Deep analysis uses at most one engine fewer than the pool has (`set_search_limit`). It usually
takes a few seconds and is cached afterwards. To measure the label and the tool on the puzzle bank:

```bash
uv run python scripts/eval_brilliance.py --n 100 --deep 30
```

## Playing the coach (the API)

```bash
docker compose up -d                       # Postgres and Redis (from the repo root)
uv run alembic upgrade head
COACH_LLM=fake uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

`COACH_LLM=fake` runs without Claude: walkthroughs keep their template text and questions get a
fixed reply. For real narration, sign in with `ant auth login` (or set `ANTHROPIC_API_KEY`) and
start with `COACH_LLM=anthropic`. Other settings (`app/settings.py`): `COACH_MODELS`
(`narration=claude-opus-5-5,ask=...`), `COACH_EFFORT` (default `medium`), `DAILY_LLM_TURNS` (per
user, counted in Redis), `REDIS_URL`, `CORS_ORIGINS`. Login is a stand-in: with `AUTH_MODE=dev`
every request is one local dev user.

A session is a game against the coach (`app/api/sessions.py`):

| Request | What it does |
|---|---|
| `POST /coach/sessions` | Start a game: `{user_color, opponent_rating?, rating?, pgn? or start_fen?}`. An imported PGN keeps its main line only (comments, variations and NAGs are dropped) and is rated in the background. |
| `GET /coach/sessions` | Your games that have moves, the last played first, up to 20: colour, coach strength, moves played, last move, position and whose turn it is. `?unfinished=true` leaves out those with a result. |
| `GET /coach/sessions/{id}` | The game with every move and its rating, and the conversation. Moves still unrated after 2 minutes lost their rating (the server stopped, say), so loading the game rates them again in the background. |
| `GET /coach/sessions/{id}/events` | Server-sent events for background work: every move's rating (`move_rated`), and `rating_done` when an imported game is rated. |
| `POST /coach/sessions/{id}/messages` | `{board_event}` or `{text, ply?}` (`ply`: the earlier move the question is about, 0 for the start); the reply streams as server-sent events ending with `done`. |
| `GET /coach/sessions/{id}/review` | A finished game's review: grades and a game Elo for both sides, the player's mistakes with better moves, and the summary if it was written. 409 while the game has no result. |
| `POST /coach/sessions/{id}/review/summary` | Claude's summary, written the first time and kept. `{summary, reason}`: `summary` is null when there is none, and `reason` says why. |
| `POST /coach/sessions/{id}/review/retry` | `{ply, uci}`: judge a second try at the mistake made at `ply`. The game isn't changed. |
| `GET /me`, `PATCH /me/profile` | The user and their rating, which sets the level of explanations. |

Board events: `move {uci, ply?}` (playing at an earlier ply replaces the later moves),
`coach_move {ply?}`, `resign`, `deep_analysis {ply}`, `quiz_guess {ply, line_ply, uci}`. The events and
their fields are listed in `app/api/events.py`; `frontend/src/api/events.ts` mirrors them.

**The move cycle** (`app/games/play.py`). Your move is saved; then, at the same time, it is rated
with `evaluate_move` and the coach picks and plays its reply, which is rated in turn. No LLM is
involved. When a move is rated brilliant, `deep_analysis` runs in the background once the cycle's
ratings are in, so the walkthrough is usually ready by the time you click; a click that comes
earlier waits for that run instead of starting another.

**The coach's strength** (`app/games/opponent.py`). The coach takes Stockfish's five best moves
at depth 12 and samples one, weighting each by how much win% it gives up: weaker settings give up
more, and never more than a cap. The strength defaults to your rating, clamped to 600-2400. To
check that the slider means something:

```bash
uv run python scripts/eval_opponent.py   # self-play at 800, 1400 and 2000
```

**The game review** (`app/games/review.py`) is computed from the ratings stored with the moves, so
it needs no engine and no LLM:

- *Accuracy* is Lichess's per-move formula on the win% each move gave up, averaged over the side's
  moves. The *opening* is the first 12 moves of each side (fewer if the pieces come off sooner),
  the *endgame* starts when 6 or fewer knights, bishops, rooks and queens are left.
- *Tactics* is chances found against missed and allowed. A chance is an engine line that mates, or
  wins material by the side's second move; recaptures don't count, and nor does winning more in a
  game that is already won. Under 3 chances there are counts but no letter.
- The *game Elo* (`app/games/strength.py`) is the coach strength that gives up as much win% per
  move, over the moves after the 5th where there was a choice and the game wasn't decided. It is
  shown as a range: against itself the coach's strength fell inside it 88% of the time, but in
  games against a person only about half the time (5 of 9), so read it as a rough guide.
- Opening names (`app/games/openings.py`) are matched by position, so transpositions get the
  right name.

Claude's summary (`app/coach/review.py`) words a few sentences on top. It goes through the claim
checker below, with one repair request; a part that still fails is dropped. It is kept in
`explanations`, so opening the review again costs nothing, and it counts as one daily turn.

To measure the Elo scale again (after changing how the coach picks moves, say), run this and copy
the constants it prints into `strength.py`. It takes about 20 minutes with 8 engines:

```bash
STOCKFISH_POOL_SIZE=8 uv run python scripts/eval_game_elo.py --out losses.json
```

**Deep analysis** (`app/coach/deep.py`). A click sends `walkthrough` straight from
`deep_analysis`: the line, the win% and material story, and the steps chosen for your level
(`app/coach/levels.py`: at most 3 for beginners under 1000, 5 up to 1800, 8 above), each with
template text built from the analysis. Then one Claude call words those steps, and `narration`
replaces the templates. Narrations are shared between users and cached in `explanations`.

**The claim checker** (`app/coach/claims.py`). Every text from Claude is checked against the
tool results of its own turn before the player sees it:

- each move is written as `[[move:SAN|pos:N]]`, and is legal in position N;
- no move is written without a tag (plain pawn pushes such as `e4` can't be told apart from
  squares, so they aren't flagged);
- each percentage matches a tool's win% within 1 point;
- each tactic named is claimable (`CLAIMABLE_THEMES`) and was reported this turn;
- "only move", "forced" and "best move" claims match the tools' marks for the move they are
  about: the move tagged in the same clause, else the nearest tagged move in the sentence. In a
  narration, "it is the only move" with no tag in its clause is about the move that part
  describes (the analysed move for the headline, that ply's move for a step). "The next best
  move" names an alternative and isn't a claim.

A failing text gets one repair request listing what failed. What still fails is replaced: in a
walkthrough by its template. An answer loses the parts that failed (status `partial`), and if
its summary fails it is replaced by a plain "I couldn't back that up" reply. Each answer is
stored with its check result in `coach_messages`, and each request in `llm_usage`.

**Questions** (`app/coach/loop.py`) run a tool loop: Claude may call `analyze_position`,
`evaluate_move`, `position_features`, `detect_motifs` and `deep_analysis`. A turn has 6 tool
calls, 8 requests and 60 seconds. Calls in one reply run together. The answer is JSON
(`ANSWER_SCHEMA`, as structured output), which the client lays out as a card:

- `summary`: the answer in one sentence;
- `points`: up to three, each with an optional `board` (a position of the turn with arrows and
  highlighted squares) and an optional `line` (moves the player steps through, with a note for
  each). A line must follow the start of an engine line a tool returned from that position
  (`Facts.supports_line`);
- `next_step` and `lesson`, each one sentence or empty.

Each text in it is checked on its own. The stored `content` is a plain-text flattening, which
later turns replay as history; the laid-out answer is in `data["answer"]`.

To measure narration quality with real Claude (about $1; it stops before calling the API unless
you pass `--yes`):

```bash
uv run python scripts/eval_narration.py --yes   # 7 brilliant moves x 3 levels
uv run python scripts/eval_narration.py --fake  # the same pipeline with the fake LLM, free
```
