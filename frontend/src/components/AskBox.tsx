import { useEffect, useRef, useState } from "react";
import type { Answer } from "../api/events";
import type { MovePreview } from "../chips";
import { AnswerCard } from "./AnswerCard";
import { CoachText } from "./CoachText";

export interface ChatEntry {
  role: "user" | "assistant";
  text: string;
  positions: Record<string, string>;
  about?: string; // the earlier move a question was about, such as "7. Nf3"
  answer?: Answer | null; // the coach's answer laid out; plain text when absent
}

/** A point of one of the coach's answers: `entry` indexes the chat. */
export interface PointRef {
  entry: number;
  point: number;
}

interface Props {
  entries: ChatEntry[];
  busy: boolean;
  shown: PointRef | null;
  about: string | null; // the earlier move questions are about now; null: the live position
  suggestion: string; // what "What was better here?" asks
  onLive: () => void;
  onAsk: (text: string) => void;
  onChip: (preview: MovePreview) => void;
  onShowBoard: (ref: PointRef) => void;
  onWalk: (ref: PointRef) => void;
}

export function AskBox({ entries, busy, shown, about, suggestion, onLive, onAsk, onChip, onShowBoard, onWalk }: Props) {
  const [text, setText] = useState("");
  const chat = useRef<HTMLOListElement>(null);

  // Follow the conversation: the newest entry in view.
  useEffect(() => {
    const list = chat.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [entries.length]);

  return (
    <section className="ask">
      <ol className="chat" data-testid="chat" ref={chat}>
        {entries.map((entry, i) => (
          <li key={i} className={entry.role}>
            {entry.about && (
              <span className="about" data-testid="chat-about">
                About {entry.about}
              </span>
            )}
            {entry.answer ? (
              <AnswerCard
                answer={entry.answer}
                positions={entry.positions}
                shownPoint={shown?.entry === i ? shown.point : null}
                onChip={onChip}
                onShowBoard={(point) => onShowBoard({ entry: i, point })}
                onWalk={(point) => onWalk({ entry: i, point })}
              />
            ) : (
              <CoachText text={entry.text} positions={entry.positions} onChip={onChip} />
            )}
          </li>
        ))}
      </ol>
      {about !== null && (
        <div className="asking-about">
          <span data-testid="asking-about">Asking about {about}</span>
          <button type="button" disabled={busy} onClick={() => onAsk(suggestion)} data-testid="ask-better">
            What was better here?
          </button>
          <button type="button" onClick={onLive}>
            Ask about now
          </button>
        </div>
      )}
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
