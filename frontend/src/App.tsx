import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api } from "./api/client";
import { ContinueGames } from "./components/ContinueGames";
import { GamePage } from "./components/GamePage";
import { NewSession } from "./components/NewSession";

function sessionFromHash(): string | null {
  const match = window.location.hash.match(/^#\/session\/([0-9a-f-]{36})$/);
  return match ? match[1]! : null;
}

export function App() {
  const [sessionId, setSessionId] = useState(sessionFromHash);
  useEffect(() => {
    const update = () => setSessionId(sessionFromHash());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);

  const session = useQuery({
    queryKey: ["session", sessionId],
    queryFn: () => api.session(sessionId!),
    enabled: sessionId !== null,
    staleTime: Infinity, // the game page keeps it current from the event stream
    gcTime: 0, // but not this copy: coming back to the game loads it as it is by then
  });

  return (
    <div className="app">
      <nav>
        <a href="#/">Chesscoach</a>
        {sessionId && <a href="#/">New game</a>}
      </nav>
      {sessionId === null ? (
        <>
          <ContinueGames />
          <NewSession onStarted={(s) => (window.location.hash = `#/session/${s.id}`)} />
        </>
      ) : session.data ? (
        <GamePage key={session.data.id} session={session.data} />
      ) : session.error ? (
        <p className="error">{session.error.message}</p>
      ) : (
        <p>Loading…</p>
      )}
    </div>
  );
}
