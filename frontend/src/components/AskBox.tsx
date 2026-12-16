import { useState } from "react";
import type { MovePreview } from "../chips";
import { CoachText } from "./CoachText";

export interface ChatEntry {
  role: "user" | "assistant";
  text: string;
  positions: Record<string, string>;
}

interface Props {
  entries: ChatEntry[];
  busy: boolean;
  onAsk: (text: string) => void;
  onChip: (preview: MovePreview) => void;
}

export function AskBox({ entries, busy, onAsk, onChip }: Props) {
  const [text, setText] = useState("");
  return (
    <section className="ask">
      <ol className="chat" data-testid="chat">
        {entries.map((entry, i) => (
          <li key={i} className={entry.role}>
            <CoachText text={entry.text} positions={entry.positions} onChip={onChip} />
          </li>
        ))}
      </ol>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim() || busy) return;
          onAsk(text.trim());
          setText("");
        }}
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Ask the coach"
          maxLength={2000}
          data-testid="ask-input"
        />
        <button type="submit" disabled={busy || !text.trim()}>
          Ask
        </button>
      </form>
    </section>
  );
}
