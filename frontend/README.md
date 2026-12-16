# Chesscoach client

Vite, React and TypeScript. Play the coach on a board, see every move rated as it is played,
and open a walkthrough of any brilliant move.

```bash
npm install
npm run dev       # http://127.0.0.1:5173, with /api forwarded to the backend on :8000
npm run lint      # type check
npm test          # unit tests (Vitest)
npm run e2e       # Playwright smoke test: starts the backend (COACH_LLM=fake) and the dev server
```

Run the backend first (see `backend/README.md`); `npm run e2e` starts it itself if it isn't
running, which needs Stockfish, Postgres and Redis. Before the first e2e run:
`npx playwright install chromium`.

- `src/api/`: the API client and the server-sent events, typed (`events.ts` mirrors
  `backend/app/api/events.py`).
- `src/game/state.ts`: the game as events build it.
- `src/walkthrough/stepper.ts`: stepping through a deep analysis, and the quiz.
- `src/chips.ts`: coach texts write moves as `[[move:SAN|pos:N]]`; each becomes a chip that puts
  the move on the board.

Licences stay permissive: react-chessboard (MIT) and chess.js (BSD-2) rather than chessground
(GPL-3.0).
