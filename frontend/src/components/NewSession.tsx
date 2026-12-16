import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { api, type NewSession as NewSessionBody } from "../api/client";
import type { SessionState } from "../api/events";

type Start = "start" | "fen" | "pgn";

export function NewSession({ onStarted }: { onStarted: (session: SessionState) => void }) {
  const me = useQuery({ queryKey: ["me"], queryFn: api.me });
  const [color, setColor] = useState<"white" | "black">("white");
  const [rating, setRating] = useState<string>("");
  const [strength, setStrength] = useState(1200);
  const [start, setStart] = useState<Start>("start");
  const [text, setText] = useState("");

  useEffect(() => {
    const known = me.data?.profile.rating;
    if (known) {
      setRating(String(known));
      setStrength(Math.min(2400, Math.max(600, known)));
    }
  }, [me.data]);

  const create = useMutation({
    mutationFn: (body: NewSessionBody) => api.createSession(body),
    onSuccess: onStarted,
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    const body: NewSessionBody = { user_color: color, opponent_rating: strength };
    const own = Number(rating);
    if (rating && own >= 100 && own <= 3500) body.rating = own;
    if (start === "fen") body.start_fen = text.trim();
    if (start === "pgn") body.pgn = text;
    create.mutate(body);
  }

  return (
    <form className="new-session" onSubmit={submit}>
      <h1>Play the coach</h1>
      <fieldset>
        <legend>You play</legend>
        {(["white", "black"] as const).map((c) => (
          <label key={c}>
            <input type="radio" name="color" checked={color === c} onChange={() => setColor(c)} />
            {c === "white" ? "White" : "Black"}
          </label>
        ))}
      </fieldset>
      <label>
        Your rating (optional)
        <input
          type="number"
          min={100}
          max={3500}
          value={rating}
          onChange={(e) => setRating(e.target.value)}
          data-testid="rating-input"
        />
      </label>
      <label>
        Coach strength: {strength}
        <input
          type="range"
          min={600}
          max={2400}
          step={50}
          value={strength}
          onChange={(e) => setStrength(Number(e.target.value))}
        />
      </label>
      <fieldset>
        <legend>Start from</legend>
        {(
          [
            ["start", "The initial position"],
            ["fen", "A position (FEN)"],
            ["pgn", "A game (PGN)"],
          ] as const
        ).map(([value, label]) => (
          <label key={value}>
            <input type="radio" name="start" checked={start === value} onChange={() => setStart(value)} />
            {label}
          </label>
        ))}
      </fieldset>
      {start !== "start" && (
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={start === "pgn" ? 8 : 2}
          placeholder={start === "pgn" ? "Paste a PGN" : "Paste a FEN"}
          data-testid="start-text"
        />
      )}
      {create.error && <p className="error">{create.error.message}</p>}
      <button type="submit" disabled={create.isPending} data-testid="start-button">
        {create.isPending ? "Starting…" : "Start"}
      </button>
    </form>
  );
}
