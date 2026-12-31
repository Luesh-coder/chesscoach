import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { ListedSession } from "../api/events";
import { ago } from "../game/ago";

function describe(game: ListedSession): string {
  const color = game.user_color === "white" ? "White" : "Black";
  return [
    game.source === "play" ? `You're ${color} vs ${game.opponent_rating}` : `Imported game, you're ${color}`,
    `move ${game.fen.split(" ")[5]}`,
    game.to_move === "user" ? "your turn" : "coach's turn",
    ago(game.played_at),
  ].join(" · ");
}

/** The games the player left before they ended. Nothing when there are none. */
export function ContinueGames() {
  const games = useQuery({ queryKey: ["unfinished"], queryFn: api.unfinished, gcTime: 0 });
  if (games.error) return <p className="continue-games error">Your unfinished games couldn't be loaded.</p>;
  if (!games.data?.sessions.length) return null;
  return (
    <section className="continue-games" data-testid="continue-games">
      <h2>Continue a game</h2>
      <ul>
        {games.data.sessions.map((game) => (
          <li key={game.id}>
            <span>{describe(game)}</span>
            <a className="button" href={`#/session/${game.id}`} data-testid={`continue-${game.id}`}>
              Continue
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
}
