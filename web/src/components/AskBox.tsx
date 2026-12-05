import { useEffect, useRef, useState } from "react";
import { useEditing } from "../editing/context";

/**
 * The prompt that opens beside a clicked card or part: "Ask Claude to change this". The words and
 * the selection go to the assistant; the answer comes back as a private preview.
 */
export function AskBox({ label }: { label: string }) {
  const editing = useEditing();
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => input.current?.focus(), []);
  if (!editing) return null;

  return (
    <form
      className="th-askbox"
      aria-label={label}
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) editing.submitAsk(text.trim());
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          e.stopPropagation();
          editing.cancelAsk();
        }
      }}
    >
      <input
        ref={input}
        className="th-askbox__input"
        aria-label={label}
        placeholder="e.g. show only the failing gates"
        value={text}
        maxLength={500}
        onChange={(e) => setText(e.target.value)}
        disabled={editing.busy}
      />
      <button type="submit" className="th-askbox__send" disabled={editing.busy || !text.trim()}>
        {editing.busy ? "Asking…" : "Ask"}
      </button>
      <button type="button" className="th-askbox__cancel" onClick={editing.cancelAsk}>
        Cancel
      </button>
    </form>
  );
}
