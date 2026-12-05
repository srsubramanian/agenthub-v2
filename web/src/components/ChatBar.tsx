import { useState } from "react";
import type { CanvasEdit } from "../api/types";

const STATUS_TEXT: Partial<Record<CanvasEdit["status"], string>> = {
  preview: "Preview: only you see this until you keep or share it.",
  review_requested: "Sent for review. Nothing changes until the approver decides.",
  empty: "No change made.",
};

/**
 * The bar along the bottom of the canvas: ask for a change to the whole canvas in words, and act on
 * the answer (Keep for yourself, Share with the team, Undo). Also lists your kept, unshared edits.
 */
export function ChatBar({
  busy,
  pending,
  lastShared,
  myEdits,
  error,
  onAsk,
  onKeep,
  onShare,
  onDiscard,
  onUndo,
  onDismiss,
}: {
  busy: boolean;
  pending: CanvasEdit | null;
  lastShared: CanvasEdit | null;
  myEdits: CanvasEdit[];
  error: string | null;
  onAsk: (request: string) => void;
  onKeep: (edit: CanvasEdit) => void;
  onShare: (edit: CanvasEdit) => void;
  onDiscard: (edit: CanvasEdit) => void;
  onUndo: (edit: CanvasEdit) => void;
  onDismiss: () => void;
}) {
  const [text, setText] = useState("");
  const [showMine, setShowMine] = useState(false);

  return (
    <section className="th-chat" aria-label="Ask the canvas">
      {error && (
        <p className="th-chat__error" role="alert">
          {error}
        </p>
      )}
      {pending && (
        <div className="th-chat__result" role="status" aria-label="Assistant answer">
          <p className="th-chat__summary">
            <span className="th-badge th-badge--preview">
              {pending.status === "review_requested" ? "Review" : "Preview"}
            </span>{" "}
            {pending.summary || "Done."}
          </p>
          <p className="th-chat__hint">
            {STATUS_TEXT[pending.status]}
            {pending.status === "review_requested" && pending.approver
              ? ` Approver: @${pending.approver}.`
              : ""}
          </p>
          {pending.issues && pending.issues.length > 0 && (
            <details className="th-chat__issues">
              <summary>{pending.issues.length} suggested change(s) not allowed</summary>
              <ul>
                {pending.issues.map((i) => (
                  <li key={i}>{i}</li>
                ))}
              </ul>
            </details>
          )}
          <div className="th-chat__buttons">
            {pending.status === "preview" ? (
              <>
                <button type="button" className="th-action" onClick={() => onKeep(pending)}>
                  Keep for me
                </button>
                <button
                  type="button"
                  className="th-action th-action--primary"
                  onClick={() => onShare(pending)}
                >
                  Share with team
                </button>
                <button type="button" className="th-action" onClick={() => onDiscard(pending)}>
                  Undo
                </button>
              </>
            ) : (
              <button type="button" className="th-action" onClick={onDismiss}>
                OK
              </button>
            )}
          </div>
        </div>
      )}
      {lastShared && !pending && (
        <div className="th-chat__result" role="status" aria-label="Shared change">
          <p className="th-chat__summary">
            Shared with the team: {lastShared.summary || lastShared.request}
          </p>
          <div className="th-chat__buttons">
            <button type="button" className="th-action" onClick={() => onUndo(lastShared)}>
              Undo
            </button>
            <button type="button" className="th-action" onClick={onDismiss}>
              OK
            </button>
          </div>
        </div>
      )}
      <form
        className="th-chat__form"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          onAsk(text.trim());
          setText("");
        }}
      >
        <input
          className="th-chat__input"
          aria-label="Describe a change to the canvas"
          placeholder="Describe a change… e.g. hide cards below 20, or click Ask on any card"
          value={text}
          maxLength={500}
          disabled={busy}
          onChange={(e) => setText(e.target.value)}
        />
        <button type="submit" className="th-action th-chat__send" disabled={busy || !text.trim()}>
          {busy ? "Asking…" : "Send"}
          <svg
            width="13"
            height="13"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinecap="round"
            strokeLinejoin="round"
            aria-hidden="true"
          >
            <line x1="22" y1="2" x2="11" y2="13" />
            <polygon points="22 2 15 22 11 13 2 9 22 2" />
          </svg>
        </button>
        {myEdits.length > 0 && (
          <button
            type="button"
            className="th-action"
            aria-expanded={showMine}
            onClick={() => setShowMine((v) => !v)}
          >
            Only you see {myEdits.length} change{myEdits.length > 1 ? "s" : ""}
          </button>
        )}
      </form>
      {showMine && myEdits.length > 0 && (
        <ul className="th-chat__mine" aria-label="Your private changes">
          {myEdits.map((e) => (
            <li key={e.id}>
              <span className="th-chat__mine-text">{e.summary || e.request}</span>
              <button type="button" className="th-action" onClick={() => onShare(e)}>
                Share
              </button>
              <button type="button" className="th-action" onClick={() => onDiscard(e)}>
                Discard
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
