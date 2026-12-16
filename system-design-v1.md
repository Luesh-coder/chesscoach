# Chesscoach.com: system design v1, the coach agent (draft)

Status: proposal from 2026-12-12. It changes the direction set in v0 (`claude/system-design-v0.md`, 2026-11-23). v0 is still the reference for the parts carried over, which this doc points to instead of repeating. Nothing here is decided yet.

## 0. What changed and why

v0 was a chess app (play bots, review games) with AI explanations added on top. v1 makes the coach the product: an agent that works out what a player is weak at, teaches concepts in a sensible order, sets practice, and checks whether the player is actually improving. It serves everyone from beginners to advanced players. The board, engine, bots and puzzles become tools the coach uses.

There are already many "AI chess coach" apps, and many of them amount to an engine game review plus a chat box. What should make this one a coach rather than a commentator:

1. **It knows the player.** A per-skill learner model built from their games, puzzles and lessons (section 2.2).
2. **It teaches in an order.** A hand-written skill graph, not concepts the LLM makes up on the spot (section 2.1).
3. **It runs structured sessions.** Lessons, drills and reviews follow fixed steps. Free chat is one mode among several (section 3).
4. **It checks its own chess claims.** Every move and evaluation it states is verified against engine output before the user sees it (section 4.4).
5. **It measures results.** Per-skill ratings, mistake rates in real games and retention show whether the teaching works (section 8).

### Carried over, changed, new

| Area | Status | Notes |
|---|---|---|
| The LLM explains but never picks moves (v0 §2) | Kept, made stricter | Now enforced by a claim checker (section 4.4) |
| Engine in two places: WASM in the browser, native on the server (v0 §2) | Kept | |
| Stack: React + TypeScript, FastAPI, Postgres, Redis, Arq (v0 §2) | Kept | |
| Move classification by win% drop (v0 §2) | Kept | |
| Analysis worker and key moments (v0 §2) | Kept | Key moments are now tagged with skills |
| Shared explanation cache (v0 §3) | Kept, smaller role | Used for one-off "explain this move" calls and pre-generated lesson text. Agent turns aren't cached whole, but their tool results are |
| Play vs bot and assisted mode (v0 §1) | Demoted | Become Sparring mode and the hint ladder inside drills. Still in the product, no longer the centre |
| Admin features (v0 §6) | Kept, extended | Adds curriculum, eval results and failed-check review |
| `weakness_stats` (v0 §3) | Replaced | By the per-skill learner model |
| `coach_messages` (v0 §3) | Reworked | Tied to coach sessions, stores tool calls |
| Skill graph, learner model, agent loop, coaching modes, evaluation | New | Sections 2–8 |

## 1. Who it's for, and what changes by level

Rating bands are rough starting points on a Lichess-style scale.

| | Beginner (~400–1000) | Intermediate (~1000–1800) | Advanced (~1800+) |
|---|---|---|---|
| What usually holds them back | Leaving pieces undefended, missing one-move threats, no opening plan | Missed tactics (forks, pins), weak endgames, middlegames without a plan | Calculation errors, positional misjudgements, shallow opening knowledge, failing to convert advantages |
| What the coach teaches | Piece safety, basic mates, opening principles, simple tactics | Tactical patterns by name, core endgames, pawn structures, making plans | Candidate moves and calculation, prophylaxis, imbalances, opening repertoire, technical endgames |
| How it talks | One idea per message, plain words, squares highlighted on the board instead of notation | Names the pattern, shows short variations | Full variations, asks for the player's own calculation first, argues alternatives |
| Game review | "What did you leave undefended?" | 1–3 teachable moments, each tied to a skill | Critical decisions, time use, where the plan went wrong |
| Practice | Puzzles with generous hints; a human-like bot at their level | Themed puzzles; playing out positions from their own mistakes | Calculation drills (solve without moving pieces), tablebase-checked endgames, repertoire drills |

Level is not one global setting. It comes from the learner model per skill, so an 1100 player who is strong at tactics but weak at endgames gets harder tactics and beginner endgame lessons.

## 2. Core concepts

### 2.1 Skill graph (the curriculum)

- A hand-written graph of about 50 skills to start, kept as YAML in the repo, loaded into the database on deploy, and versioned. The LLM teaches from it but never edits it.
- Each skill has:
  - an id (e.g. `tactics.fork`), name, game phase and level band
  - prerequisite skills
  - the Lichess puzzle themes that match it
  - a detector: how to spot this skill (or its absence) in the user's own games
  - a lesson spec: the key idea, 2–4 example positions, common misconceptions, and the filter for checkpoint puzzles
- Example slice:

```
basics.piece_values -> basics.hanging_pieces -> tactics.double_attack -> tactics.fork
                                             -> tactics.pin -> tactics.skewer
basics.mate_patterns -> mates.back_rank -> tactics.deflection
endgames.king_and_pawn -> endgames.opposition -> endgames.rook_lucena
```

- **Drill content comes almost free.** The Lichess puzzle database has about 6 million puzzles from real games. Each one is rated and tagged with themes, and the set is public domain. The CSV fields are `PuzzleId, FEN, Moves, Rating, RatingDeviation, Popularity, NbPlays, Themes, GameUrl, OpeningTags`. Mapping a skill to themes such as `fork`, `pin`, `backRankMate` or `hangingPiece` gives thousands of rated drills per skill.
- **Positional skills need hand-picked content.** Tactical puzzles don't cover pawn structure, outposts or plans well, so those skills get hand-picked example positions. One open-source set of positional puzzles mined from Lichess games (neilgd/chess-position-analysis-results) is worth evaluating.

### 2.2 Learner model

- **Per-skill rating.** Each (user, skill) pair has a Glicko-2 rating. This is the same approach Lichess uses for puzzle ratings, where each attempt counts as a rated game between the player and the puzzle. Puzzles already have ratings, so per-skill ratings need almost no extra machinery. Mastery is shown as the chance of solving a puzzle at the skill's target rating.
- **Evidence sources:**
  - Puzzle attempts. The strongest signal; each hint used reduces the credit.
  - The user's own games. A missed fork counts against `tactics.fork`; a fork they found counts for it.
  - Lesson checkpoints and the onboarding assessment.
- **Spaced repetition.** The user's own mistakes and failed puzzles come back on a schedule, using FSRS via py-fsrs (MIT licence).
- **Profile.** Overall rating estimate (from a linked account or the assessment), goals, minutes per day, preferred explanation style.
- **Coach notes.** Short observations the agent can write through a tool, e.g. "rushes when short on time". Each note must point to evidence, notes are capped per user, and the user can see and delete them.

### 2.3 The coach agent

- **One LLM with tool calling**, run by the backend in a loop. Not a multi-agent system.
- **Mode playbooks** (section 3) decide what the agent does at each step of a session.
- **Hand-rolled loop, not a framework.** The loop is roughly 200 lines on top of the provider's native tool calling, behind v0's LLM adapter. It is the core of the product, and owning it gives full control over budgets, streaming, logging and the claim checker. Revisit if the needs outgrow it.

## 3. Coaching modes

Each mode is a small state machine with fixed steps; the agent fills in the content. Only Ask mode is open chat. This keeps sessions from drifting and makes them testable.

1. **Onboarding and assessment**
   1. Link a Lichess or Chess.com account and import the last 50–100 games.
   2. The analysis worker finds mistakes and tags them with skills.
   3. The user solves 10–15 placement puzzles spread across skill areas, getting harder or easier as they go.
   4. The coach presents a diagnosis ("your three biggest leaks") and a first weekly plan.
2. **Lesson** (one skill)
   1. Hook: a position from the user's own game where they missed this idea; a curated one if none exists.
   2. Teach one idea.
   3. Work through 2–3 guided examples by asking questions ("what does your knight attack from d5?").
   4. Checkpoint puzzles. Passing them updates the skill rating.
   5. Recap, and what to watch for in their next games.
3. **Drill**
   - Puzzle sets chosen by the learner model: due review items first, then the weakest skills.
   - Uses the hint ladder from v0 §5; each hint reduces the credit.
   - The coach explains only on a miss or when asked.
4. **Game review** (for games played here or imported)
   1. The analysis worker runs.
   2. The coach picks 1–3 teachable moments, each mapped to a skill.
   3. At each one it asks "what would you play here?" before revealing the answer.
   4. It offers a lesson or drill for the skills involved.
5. **Sparring**
   - Play from a chosen position or opening against a human-like bot at a target level, e.g. converting a won rook endgame or trying out a new opening.
   - The coach stays quiet unless asked, then debriefs at the end.
6. **Ask the coach**
   - Open questions about any position or concept. Answers still come from tools.
7. **Weekly plan and check-in**
   - A plan built from the learner model, goals and time budget.
   - A weekly recap of what measurably changed.

## 4. Agent architecture

### 4.1 One coach turn

1. The client calls `POST /coach/sessions/{id}/messages` with text, a board event (the user moved a piece or finished a puzzle), or both.
2. The orchestrator loads:
   - the session state: mode, step, current FEN
   - the last N messages
   - a short learner summary: weakest skills, level for the skills in play, goals
3. It builds the prompt: coach persona, pedagogy block for the level, instructions for the current mode and step, and tool definitions.
4. Tool loop: the model calls tools, the executor runs them with validated arguments and timeouts, and the results go back to the model.
   - Limits per turn: at most ~6 tool calls, a token cap and a wall-clock timeout.
   - While tools run, the client gets status events ("analysing position…").
5. The draft answer goes through the claim checker (section 4.4).
   - On failure: one repair pass with the error attached.
   - On a second failure: a plain templated answer built from the tool data.
6. The checked answer streams over SSE, mixed with UI events (set the board, draw arrows, start a drill).
   - Checking before streaming adds a second or so of delay. That's acceptable because answers are short, and it means the user never sees an unchecked claim.
7. Persist the messages, tool calls and results, token cost and latency, then apply learner-model updates.

### 4.2 Tools

Every tool is backed by deterministic code. The LLM only decides which to call and how to explain the results.

| Tool | Returns | Backed by |
|---|---|---|
| `analyze_position(fen, multipv, depth)` | Top lines, evaluations, win% | Server Stockfish |
| `evaluate_move(fen, move)` | Win% drop, classification, refutation line | Server Stockfish |
| `position_features(fen, move?)` | Material swing, undefended pieces, checks, pins, threats created or allowed | python-chess feature extractor (v0 §2) |
| `detect_motifs(fen, line)` | Tactical themes in a line (fork, pin, skewer…) | Motif tagger (section 5) |
| `human_moves(fen, rating)` | Moves players at a given rating tend to play here | Maia (section 5) |
| `get_learner_summary()` | Weakest skills, recent mistakes, goals, notes | Learner model |
| `find_puzzles(skill_id or themes, rating_range, n)` | Rated puzzles | Puzzle bank |
| `find_examples(skill_id, source)` | Positions showing a concept, from the user's games or curated | Analysed games + skill YAML |
| `get_key_moments(game_id)` | Classified moments with skill tags | Analysis worker output |
| `opening_stats(fen)` | Popular moves and results | Lichess opening explorer (cached) |
| `tablebase(fen)` | Exact result for positions with up to 7 pieces | Lichess tablebase API (cached) |
| `show_on_board(fen, arrows, highlights)` | UI event | Client |
| `start_activity(type, payload)` | UI event: drill, checkpoint, sparring game | Client |
| `record_observation(skill_id, outcome, source_ref, note?)` | Learner-model evidence | Server, validated |

- **`human_moves` is a differentiator.** It lets the coach say "most players at your level play Bxf7 here; here's why it fails", which engines alone can't.
- **The agent can't change ratings directly.** It records evidence only through `record_observation`, and the server rejects evidence without a real source (a puzzle attempt, a game ply, a checkpoint). Ratings move only from actual attempts.

### 4.3 Teaching by level

- Each level band has its own pedagogy block, versioned in `prompt_templates`.
- Rules in every block:
  - One idea per message.
  - Ask before telling when the user can find the idea themselves.
  - Keep variations short for beginners: a few moves at most.
  - For beginners, name squares and highlight them on the board rather than giving bare notation.
- The level used in a turn is the user's level in the skill being taught, not their overall rating.

### 4.4 Claim checker

Every chess fact in an answer must trace back to a tool result from the current session.

- **Moves are tagged.** The model writes moves as `[[move:Nf5|pos:3]]`, where `pos` refers to a position returned by a tool earlier in the turn. The client renders these as clickable move chips that show the move on the board. Tagging makes checking reliable and also improves the UI.
- **Checks run on every answer:**
  - Every tagged move is legal in its referenced position (python-chess).
  - "Best move" claims match the engine's top lines.
  - Material, mate and evaluation claims match tool outputs.
  - Motif names stated as fact match the tagger's output.
  - Untagged move-like text gets flagged.
- **Failures are logged with the turn** and feed the eval set (section 8).

Other guardrails:

- Per-user daily limits on turns and tokens (v0's `app_config`).
- Comments inside imported PGNs are stripped before anything reaches the model, since they are untrusted text.

### 4.5 Cost and latency

- Tool results are cached by (Zobrist hash, tool, parameters). Openings and common positions repeat constantly across users.
- **Model routing:** a smaller, cheaper model for drills, hints and routine turns; a stronger model for reviews, lessons and plans. Configured in `app_config`.
- One agent turn costs several LLM calls, not one, so each mode has its own budget. `llm_usage` records the session id so cost per mode is visible.
- Text that doesn't depend on the user, such as lesson introductions for curated positions, is pre-generated and cached like v0's explanations.

## 5. Components that change from v0

| Component | Choice | Notes |
|---|---|---|
| Agent orchestrator | Module inside the FastAPI app | Loop, tool registry, budgets, SSE |
| LLM | v0's adapter, using native tool calling | Model routing per mode |
| Puzzle bank | Lichess puzzle CSV loaded into Postgres, GIN index on themes | Refresh periodically |
| Motif tagger | Lichess's puzzle tagger (lichess-puzzler), or our own detectors | Its pip-installable refactor `chess-puzzler` is AGPL-3.0, so using it makes the app AGPL. Check upstream's licence too. See decision 2 |
| Human-like engine | Maia-2 for the MVP; evaluate Maia-3 | Maia-2: MIT licence, `pip install maia2`, Python 3.10–3.12, CPU works. Maia-3: covers ratings 600–2600, runs as a UCI engine, and is now the authors' recommendation for new projects, but reports of its licence conflict, so read the repo before adopting |
| Bots | Stockfish skill levels plus Maia | Stockfish's `UCI_Elo` floor (~1300, v0 §2) makes Maia the better choice for beginner bots |
| Spaced repetition | py-fsrs | MIT |
| Lichess game import | `GET /api/games/user/{username}` streaming ndjson | Runs in the worker with backoff |
| Chess.com game import | Published-Data API monthly archives (`/pub/player/{username}/games/{year}/{month}`) | Read-only. Chess.com asks clients to send a User-Agent with contact details. Developers report occasional archive errors, so retry and tolerate gaps |
| Opening explorer, tablebase | Lichess APIs, cached | The explorer now requires an OAuth token. A GitHub issue reported it returning 429s for a stretch after an infrastructure incident in Feb 2026, so treat it as optional |
| Curriculum | YAML in the repo, loaded into `skills` on deploy | |
| Eval harness | Offline test suite run in CI, plus an admin results page | Section 8 |

## 6. Database changes

**Kept from v0:**

- Core tables: `users`, `user_settings`, `bots`, `games`, `moves`, `analyses`, `move_evals`, `explanations`
- Phase 2 tables, now part of the plan: `puzzles`, `puzzle_attempts`, `reports`, `llm_usage`, `prompt_templates`, `app_config`, `audit_log`

**Removed:** `weakness_stats`. **Reworked:** `coach_messages`.

**Changes to existing tables:**

- `puzzles`: add `lichess_id`, `popularity`, `nb_plays`, `opening_tags`; GIN index on `themes`
- `puzzle_attempts`: add `session_id` (nullable)
- `move_evals`: add `skill_ids text[]` (skills detected at that ply)
- `llm_usage`: add `session_id`

**New tables:**

```
linked_accounts
  user_id         uuid FK users
  provider        enum(lichess, chesscom)
  username        text
  last_synced_at  timestamptz NULL
  PK (user_id, provider)

learner_profiles
  user_id         uuid PK FK users
  rating_est      int NULL
  rating_source   enum(lichess, chesscom, assessment, games) NULL
  goals           jsonb                -- e.g. {"target_rating": 1500, "focus": ["endgames"]}
  minutes_per_day int NULL
  onboarding      enum(not_started, in_progress, done)
  updated_at      timestamptz

skills                                 -- loaded from the curriculum YAML
  id              text PK              -- "tactics.fork"
  name            text
  phase           enum(opening, middlegame, endgame, general)
  level_band      enum(beginner, intermediate, advanced)
  prerequisites   text[]
  puzzle_themes   text[]               -- Lichess theme tags
  detector        text NULL            -- motif detector used on the user's games
  lesson_spec     jsonb                -- key idea, example FENs, misconceptions, checkpoint filter
  curriculum_version int

learner_skills                         -- current state; can be rebuilt from skill_evidence
  user_id         uuid FK users
  skill_id        text FK skills
  rating          numeric              -- Glicko-2
  rd              numeric
  volatility      numeric
  attempts        int
  last_practiced_at timestamptz NULL
  PK (user_id, skill_id)

skill_evidence                         -- append-only
  id              bigserial PK
  user_id         uuid FK users
  skill_id        text FK skills
  source          enum(puzzle, game, lesson_checkpoint, assessment)
  source_ref      text                 -- puzzle_attempt id, "game_id:ply", ...
  outcome         numeric              -- 1 solved, 0 failed, partial credit after hints
  opponent_rating int NULL             -- puzzle rating, for the Glicko update
  created_at      timestamptz

review_items                           -- spaced repetition (FSRS)
  id              bigserial PK
  user_id         uuid FK users
  item_type       enum(puzzle, own_mistake)
  item_ref        text
  skill_id        text NULL FK skills
  fsrs_state      jsonb                -- stability, difficulty, state, step
  due_at          timestamptz
  INDEX (user_id, due_at)

coach_sessions
  id              uuid PK
  user_id         uuid FK users
  mode            enum(onboarding, lesson, drill, review, sparring, ask, plan)
  skill_id        text NULL FK skills
  game_id         uuid NULL FK games
  state           jsonb                -- current step, board FEN, activity ids
  status          enum(active, completed, abandoned)
  started_at, ended_at  timestamptz

coach_messages                         -- replaces v0's coach_messages
  id              bigserial PK
  session_id      uuid FK coach_sessions
  role            enum(user, assistant, tool)
  content         text NULL
  tool_name       text NULL
  tool_args       jsonb NULL
  tool_result     jsonb NULL
  ui_events       jsonb NULL
  check_status    enum(passed, repaired, fallback) NULL
  prompt_version  int NULL
  model           text NULL
  created_at      timestamptz

coach_notes                            -- capped per user; visible and deletable by the user
  id              bigserial PK
  user_id         uuid FK users
  skill_id        text NULL FK skills
  text            text
  evidence_ref    text
  session_id      uuid FK coach_sessions
  created_at      timestamptz

training_plans
  id              uuid PK
  user_id         uuid FK users
  week_start      date
  items           jsonb                -- [{skill_id, activity, target, done}]
  status          enum(active, completed, replaced)
```

Schema notes:

- `skill_evidence` is the source of truth; `learner_skills` is a cache of it. If the rating maths changes, ratings can be recomputed from history.
- Storing tool calls and check results in `coach_messages` means any bad turn can be replayed exactly, and copied into the eval set.

## 7. API changes

```
Linked accounts and onboarding
  POST   /me/linked-accounts               {provider, username}   -> starts an import job
  POST   /me/linked-accounts/{provider}/sync
  POST   /onboarding/start                 -> creates an onboarding coach session

Coach sessions
  POST   /coach/sessions                   {mode, skill_id?, game_id?, start_fen?}
  POST   /coach/sessions/{id}/messages     {text?, board_event?}
                                           -> SSE events: status | text | ui_event | done
  GET    /coach/sessions/{id}              state + messages
  POST   /coach/sessions/{id}/end
  GET    /coach/sessions?mode=&cursor=

Learner
  GET    /me/profile                       PATCH /me/profile    goals, minutes_per_day
  GET    /me/skills                        per-skill rating, trend, next review date
  GET    /me/notes                         DELETE /me/notes/{id}
  GET    /me/plan                          POST /me/plan/regenerate

Curriculum and practice
  GET    /skills                           GET /skills/{id}
  GET    /drills/next?skill_id=            due review items first, then targeted puzzles
  POST   /puzzles/{id}/attempts            {solved, hints_used, time_ms, session_id?}
                                           -> updates the learner model
```

- `board_event` examples: `{"type": "move", "uci": "g1f3"}` and `{"type": "puzzle_result", "puzzle_id": "...", "solved": true, "hints_used": 1}`.
- Kept from v0 §4: auth, bots, games, analysis, admin.
- Folded into sessions: `/coach/explain` and `/coach/ask` become Ask mode.
- Renamed: `/me/weaknesses` becomes `/me/skills`.
- New admin endpoints: curriculum version, eval results per prompt version, sessions with failed claim checks.

## 8. Measuring whether the coach works

1. **Correctness.** Automated; runs on every prompt or model change.
   - A fixed set of ~200 positions across levels and game phases, each with the facts an answer must get right.
   - Metrics:
     - illegal-move rate (target 0)
     - accuracy of "best move" claims against the engine
     - accuracy of motif claims against the tagger
     - how often the claim checker had to repair or fall back
2. **Teaching quality.**
   - A rubric: fits the level, one idea per message, asks before telling, concise, no unsupported claims.
   - Scored by an LLM judge, plus regular human side-by-side comparisons of prompt versions.
   - A prompt version goes live only if it passes the correctness thresholds and doesn't lose the side-by-side.
3. **Learner outcomes.** Product metrics.
   - Per-skill rating gains for taught skills compared with untaught ones
   - Spaced-repetition retention
   - Mistakes per game by skill, over time
   - Rating trend on linked accounts
   - Week-over-week return rate

## 9. Build order

Each step ends with something you can demo.

1. **Tool layer.** Server Stockfish pool, `analyze_position`, `evaluate_move`, the feature extractor, Lichess puzzle import, and motif detection for a handful of themes. Unit tests against known positions.
2. **Ask mode end to end.** Agent loop, tool calling, claim checker, SSE with board events, move chips in the UI. Start a small correctness suite here. First real demo: ask anything about a position and get answers you can trust.
3. **Game import and review mode.** Lichess and Chess.com import in the worker, the analysis worker from v0, key moments tagged with skills, review sessions.
4. **Skill graph, learner model, drills.** About 50 skills in YAML, Glicko-2 per skill, Drill mode with the hint ladder, FSRS reviews.
5. **Lessons, onboarding, weekly plan.** Mode playbooks, the placement assessment, plan generation.
6. **Full eval harness and admin.** Correctness suite in CI, prompt versions gated on eval results, cost dashboard.
7. **Sparring, human-like bots, progress dashboard.**

Auth and a basic board (v0 build step 1) come first, kept minimal.

## 10. Decisions to make

1. **Play vs bot and assisted mode.** This doc assumes they stay, as Sparring mode and the drill hint ladder. Confirm, or cut them.
2. **Licensing.**
   - Release the app as open source under AGPL-3.0: allows the lichess-puzzler tagger and possibly Maia-3.
   - Keep it closed or permissively licensed: means writing our own motif detectors and using Maia-2 (MIT).
3. **Accounts.** The learner model needs persistent users. Require an account for everything except perhaps a guest Ask mode?
4. **Curriculum.** Write the ~50 skills from scratch, or adapt an existing progression?
5. **LLM budget and models.** Agent turns cost several calls each. Daily limits, and is there a free and a paid tier?
6. **Positional content.** Where do example positions for strategic skills come from?
7. **Later.** Mobile app, voice coaching.

## Sources

- Lichess puzzle database: https://database.lichess.org/#puzzles
- Lichess puzzle themes (public-domain note): https://lichess.org/training/themes
- lichess-puzzler (theme tagger): https://github.com/ornicar/lichess-puzzler
- chess-puzzler, AGPL refactor of the tagger: https://pypi.org/project/chess-puzzler/
- Positional puzzles from Lichess games: https://github.com/neilgd/chess-position-analysis-results
- Maia-2: https://github.com/CSSLab/maia2
- Maia-3: https://github.com/CSSLab/maia3 and https://lichess.org/@/ashtonanderson/blog/introducing-maia-3-free-and-open-source/vCPPRtX3
- py-fsrs: https://github.com/open-spaced-repetition/py-fsrs
- Lichess opening explorer now requires authentication: https://lichess.org/@/thibault/blog/the-opening-explorer-now-requires-authentication/FSWh9Zg3
- Explorer 429s after Feb 2026 incident: https://github.com/lichess-org/lila/issues/19610
- Lichess API: https://lichess.org/api
- Chess.com Published-Data API: https://www.chess.com/news/view/published-data-api
- Chess.com PubAPI usage notes (User-Agent): https://support.chess.com/en/articles/9650547-what-is-the-pubapi-and-how-do-i-use-it
