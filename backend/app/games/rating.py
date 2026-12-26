"""Rating a game's unrated moves, one by one, in the background: an imported game, or moves whose
rating was lost when the server stopped.

The events go to the session's event stream (``Services.broker``, topic = game id), so the
move list fills in live. One move at a time: an imported game must not hold up the engines
the player's own moves are rated with.
"""

from __future__ import annotations

import uuid

from app.api.events import Event
from app.games.play import load_game, prepare_deep_analysis, rate_move
from app.services import Services


async def rate_unrated_moves(services: Services, game_id: uuid.UUID) -> int:
    """Rate every unrated move; returns how many were rated. One run per game at a time: a second
    one returns at once."""
    if game_id in services.rating_games:
        return 0
    services.rating_games.add(game_id)
    try:
        return await _rate_unrated(services, game_id)
    finally:
        services.rating_games.discard(game_id)


async def _rate_unrated(services: Services, game_id: uuid.UUID) -> int:
    async with services.sessionmaker() as session:
        view = await load_game(session, game_id)
    topic = str(game_id)
    rated, brilliant = 0, []
    for row in view.moves:
        if row.classification is not None:
            continue
        event = await rate_move(services, game_id, row.ply, row.fen_before, row.uci)
        if event is not None:
            rated += 1
            services.broker.publish(topic, event)
            if event.data["brilliant"]:
                brilliant.append((row.fen_before, row.uci))
    services.broker.publish(topic, Event("rating_done", {"game_id": topic}))
    for fen, uci in brilliant:
        prepare_deep_analysis(services, fen, uci)
    return rated
