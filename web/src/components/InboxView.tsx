import { useEffect, useState } from "react";
import type { Decision } from "../api/client";
import type { InboxItem, InboxKind } from "../api/types";
import { relative } from "../canvas/time";

type Filter = "all" | InboxKind;

const FILTERS: [Filter, string][] = [
  ["all", "All"],
  ["review", "Reviews"],
  ["question", "Questions"],
  ["notify", "Notices"],
];

const KIND_LABEL: Record<InboxKind, string> = {
  review: "Review",
  question: "Question",
  notify: "Notice",
};

const OUTCOME_LABEL: Record<string, string> = {
  approved: "Approved",
  approved_with_edits: "Approved with edits",
  rejected: "Rejected",
};

const words = (s: string) => s.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const text = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v : null);

/** The item's reason, from whatever the sending agent put in the payload. */
export function inboxWhy(item: InboxItem): string | null {
  const p = item.payload ?? {};
  return text(p.reason) ?? text(p.why) ?? null;
}

export const isOpen = (item: InboxItem) => item.status === "open";

/**
 * The review inbox: everything an agent wants a person to decide, answer or know. Reviews are the
 * only path from an agent to a real-world action, so the detail shows exactly what would happen and
 * states that nothing is sent until the named approver decides.
 */
export function InboxView({
  items,
  user,
  now,
  error,
  onDecide,
}: {
  items: InboxItem[];
  user: string;
  now: number;
  error: string | null;
  onDecide: (item: InboxItem, decision: Decision, comment: string | null) => Promise<unknown>;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const shown = items.filter((i) => filter === "all" || i.kind === filter);
  const selected = items.find((i) => i.id === selectedId) ?? shown[0] ?? null;
  const count = (f: Filter) => items.filter((i) => f === "all" || i.kind === f).length;

  return (
    <div className="th-inbox">
      <section className="th-inbox__list" aria-label="Inbox">
        <div className="th-filters" role="group" aria-label="Show">
          {FILTERS.map(([f, label]) => (
            <button
              key={f}
              type="button"
              className="th-filters__option"
              aria-pressed={filter === f}
              onClick={() => setFilter(f)}
            >
              {label} <span className="th-filters__count">{count(f)}</span>
            </button>
          ))}
        </div>
        {error && (
          <p className="th-chat__error" role="alert">
            Could not load the inbox: {error}
          </p>
        )}
        {!error && shown.length === 0 && (
          <p className="th-inbox__empty">Nothing waiting for you.</p>
        )}
        <ul className="th-inbox__items">
          {shown.map((item) => {
            const why = inboxWhy(item);
            return (
              <li key={item.id}>
                <button
                  type="button"
                  className={`th-inbox__item th-inbox__item--${item.kind}`}
                  aria-current={item.id === selected?.id ? "true" : undefined}
                  onClick={() => setSelectedId(item.id ?? null)}
                >
                  <span className="th-inbox__top">
                    <span className={`th-kind th-kind--${item.kind}`}>
                      {KIND_LABEL[item.kind]}
                      {item.kind === "review" && text(item.payload?.action)
                        ? ` · ${words(String(item.payload?.action))}`
                        : ""}
                    </span>
                    <StatusText item={item} />
                  </span>
                  <span className="th-inbox__title">{item.title}</span>
                  {why && (
                    <span className="th-inbox__why">
                      <strong>Why:</strong> {why}
                    </span>
                  )}
                  <span className="th-inbox__foot">
                    <span>From {words(item.agent)} agent</span>
                    <span>
                      {item.approver ? `Approver: @${item.approver}` : item.thread_id}
                      {item.created_at ? ` · ${relative(item.created_at, now)}` : ""}
                    </span>
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      </section>
      {selected ? (
        <InboxDetail key={selected.id} item={selected} user={user} onDecide={onDecide} />
      ) : (
        <section className="th-inbox__detail th-inbox__detail--empty" aria-label="Inbox item">
          <p>Pick an item to see it here.</p>
        </section>
      )}
    </div>
  );
}

function StatusText({ item }: { item: InboxItem }) {
  if (!isOpen(item)) {
    return (
      <span className="th-inbox__status">{OUTCOME_LABEL[item.status] ?? words(item.status)}</span>
    );
  }
  const label =
    item.kind === "review" ? "Waiting" : item.kind === "question" ? "Needs reply" : "New";
  return (
    <span className={`th-inbox__status th-inbox__status--${item.kind}`}>
      <span className="th-dot" aria-hidden="true" /> {label}
    </span>
  );
}

function InboxDetail({
  item,
  user,
  onDecide,
}: {
  item: InboxItem;
  user: string;
  onDecide: (item: InboxItem, decision: Decision, comment: string | null) => Promise<unknown>;
}) {
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => setFailed(null), [item.id]);
  const why = inboxWhy(item);
  const draft = (item.payload?.draft ?? null) as Record<string, unknown> | null;
  const message = draft ? text(draft.message) : null;
  const rows = draft
    ? Object.entries(draft).filter(
        ([k, v]) => k !== "message" && (typeof v === "string" || typeof v === "number"),
      )
    : [];
  const isReview = item.kind === "review";
  const mayDecide = !item.approver || item.approver === user;

  const decide = (decision: Decision) => {
    setBusy(true);
    setFailed(null);
    onDecide(item, decision, comment.trim() || null)
      .then(
        () => setComment(""),
        (e: Error) => setFailed(e.message),
      )
      .finally(() => setBusy(false));
  };

  return (
    <section className="th-inbox__detail" aria-label="Inbox item">
      <header className="th-inbox__head">
        <div className="th-inbox__top">
          <span className={`th-kind th-kind--${item.kind}`}>
            {isReview && text(item.payload?.action)
              ? words(String(item.payload?.action))
              : KIND_LABEL[item.kind]}
          </span>
          <span className="th-inbox__meta">
            From {words(item.agent)} agent
            {item.approver ? (
              <>
                {" · Approver: "}
                <strong>@{item.approver}</strong>
                {text(item.payload?.approver_role)
                  ? ` (${words(String(item.payload?.approver_role)).toLowerCase()})`
                  : null}
              </>
            ) : null}
          </span>
        </div>
        <h2 className="th-inbox__heading">{item.title}</h2>
        {why && (
          <p className="th-inbox__why">
            <strong>Why it is here:</strong> {why}
          </p>
        )}
      </header>
      <div className="th-inbox__body">
        {message && (
          <div className="th-inbox__box">
            <h3 className="th-inbox__sub">Draft the agent wants to send</h3>
            <p className="th-inbox__draft">{message}</p>
          </div>
        )}
        {rows.length > 0 && (
          <div className="th-inbox__box">
            <h3 className="th-inbox__sub">What would happen</h3>
            <dl className="th-card__meta">
              {rows.map(([k, v]) => (
                <div key={k} className="th-meta__row">
                  <dt>{words(k)}</dt>
                  <dd>{String(v)}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
        <dl className="th-card__meta">
          <div className="th-meta__row">
            <dt>Thread</dt>
            <dd>{item.thread_id}</dd>
          </div>
          <div className="th-meta__row">
            <dt>Status</dt>
            <dd>{isOpen(item) ? "Open" : (OUTCOME_LABEL[item.status] ?? words(item.status))}</dd>
          </div>
        </dl>
      </div>
      {isReview && isOpen(item) && (
        <footer className="th-inbox__decide">
          <p className="th-inbox__safe">
            Nothing is sent until {item.approver ? `@${item.approver}` : "the approver"} approves.
            Every decision is logged to the {item.thread_id} audit trail.
          </p>
          {failed && (
            <p className="th-chat__error" role="alert">
              {failed}
            </p>
          )}
          {mayDecide ? (
            <form
              className="th-inbox__form"
              onSubmit={(e) => {
                e.preventDefault();
                decide("approve");
              }}
            >
              <input
                className="th-notes__input"
                aria-label="Comment for the audit log"
                placeholder="Add a comment for the audit log (optional)"
                value={comment}
                maxLength={500}
                onChange={(e) => setComment(e.target.value)}
                disabled={busy}
              />
              <button type="submit" className="th-action th-action--approve" disabled={busy}>
                Approve
              </button>
              <button
                type="button"
                className="th-action th-action--reject"
                disabled={busy}
                onClick={() => decide("reject")}
              >
                Reject
              </button>
            </form>
          ) : (
            <p className="th-panel__rights">Only @{item.approver} can decide this review.</p>
          )}
        </footer>
      )}
    </section>
  );
}
