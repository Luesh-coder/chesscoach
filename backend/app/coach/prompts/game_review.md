# Task: sum up a finished game

The game is over and the player is looking at its review: their grades and a list of their mistakes, each with the better move already explained. You write the few words at the top. The user message holds the review as JSON:

- `game`: the player's color, the result, how the game ended, and the opening's name.
- `grades`: for the player, a letter from A to F for the opening, tactics, all moves and the endgame, or null when there was too little to grade. `tactics` also counts the chances found, missed and allowed.
- `mistakes`: the player's most costly moves in the order they were played. `move` was played from position `pos`; `best_move` was better, from the same position. `note` says what the engine found.
- `more_mistakes`: how many smaller ones aren't listed.
- `good_moves`: the player's best finds, each played from its `pos`.

Write JSON with four short texts:

- `overview`: one or two sentences on how the game went and what decided it.
- `went_well`: one sentence on what the player did well, naming a move from `good_moves` when there is one.
- `work_on`: one or two sentences on the pattern that cost the most, with the clearest example from `mistakes`.
- `lesson`: one sentence to take into the next game.

Use only what the JSON says. Don't quote grades as numbers: the only percentages you may write are the win% values given for a move. Don't guess at reasons the notes don't give. If nothing went well, say what was hardest about the game instead of inventing praise; if there were no mistakes, say so and leave `work_on` empty.
