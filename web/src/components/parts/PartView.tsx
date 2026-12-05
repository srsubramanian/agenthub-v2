import type { Part, Status } from "../../api/types";
import { clock, relative } from "../../canvas/time";
import { Sparkline } from "./Sparkline";

const STATUS_MARK: Record<Status, string> = {
  ok: "✓",
  warn: "!",
  fail: "✕",
  pending: "…",
  unknown: "?",
};

export function formatValue(value: number | string | null | undefined, unit?: string | null) {
  if (value === null || value === undefined) return "–";
  const v = typeof value === "number" ? Number(value.toFixed(2)).toString() : value;
  return unit ? `${v}${unit === "%" ? "" : " "}${unit}` : v;
}

/** Renders one catalog part. Unknown types degrade to their fallback text. */
export function PartView({ part, now }: { part: Part; now: number }) {
  switch (part.type) {
    case "stat":
      return (
        <div className={`th-part th-stat th-tone--${part.tone ?? "neutral"}`}>
          <span className="th-stat__value">{formatValue(part.value, part.unit)}</span>
          {part.delta !== null && part.delta !== undefined && (
            <span className="th-stat__delta">
              {part.delta > 0 ? "▲" : part.delta < 0 ? "▼" : "■"} {Math.abs(part.delta)}
            </span>
          )}
          <span className="th-stat__label">{part.label}</span>
        </div>
      );
    case "sparkline":
      return (
        <div className="th-part th-spark">
          <span className="th-part__label">
            {part.label}
            {part.points?.length ? `: ${formatValue(part.points.at(-1), part.unit)}` : ""}
          </span>
          <Sparkline points={part.points ?? []} threshold={part.threshold} label={part.label} />
        </div>
      );
    case "table":
      return (
        <table className="th-part th-table">
          <thead>
            <tr>
              {part.columns.map((c) => (
                <th key={c} scope="col">
                  {c}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(part.rows ?? []).map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>{cell ?? "–"}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      );
    case "timeline":
      return (
        <ol className="th-part th-timeline">
          {part.events.map((e, i) => (
            <li key={i} className={`th-tone--${e.tone ?? "neutral"}`}>
              <time dateTime={e.at}>{clock(e.at)}</time> {e.label}
            </li>
          ))}
        </ol>
      );
    case "status_list":
      return (
        <div className="th-part">
          {part.title && <span className="th-part__label">{part.title}</span>}
          <ul className="th-status-list">
            {part.items.map((it) => (
              <li key={it.label} className={`th-status th-status--${it.status}`}>
                <span className="th-status__label">{it.label}</span>
                <span className="th-visually-hidden">: {it.status}</span>
                <span className="th-status__detail">{it.detail ?? ""}</span>
                <span className="th-status__state" aria-hidden="true">
                  <span className="th-status__mark">{STATUS_MARK[it.status]}</span>
                  {it.status}
                </span>
              </li>
            ))}
          </ul>
        </div>
      );
    case "person":
      return (
        <p className="th-part th-person">
          <span className="th-person__name">{part.name}</span>
          <span className="th-person__role">{part.role}</span>
          {part.handle && <span className="th-person__handle">@{part.handle}</span>}
        </p>
      );
    case "callout":
      return <p className={`th-part th-callout th-tone--${part.tone ?? "info"}`}>{part.text}</p>;
    case "diff":
      return (
        <table className="th-part th-table th-diff">
          <thead>
            <tr>
              <th scope="col">What</th>
              <th scope="col">Before</th>
              <th scope="col">After</th>
            </tr>
          </thead>
          <tbody>
            {part.rows.map((r) => (
              <tr key={r.field} className={r.before !== r.after ? "th-diff--changed" : undefined}>
                <td>{r.field}</td>
                <td>{r.before ?? "–"}</td>
                <td>{r.after ?? "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      );
    case "progress":
      return (
        <div className={`th-part th-progress th-tone--${part.tone ?? "neutral"}`}>
          <span className="th-part__label">
            {part.label}: {part.done} / {part.total}
          </span>
          <progress value={part.done} max={part.total} aria-label={part.label} />
        </div>
      );
    case "countdown":
      return (
        <p className="th-part th-countdown">
          <span className="th-part__label">{part.label}</span>{" "}
          <time dateTime={part.at} className="th-countdown__value">
            {relative(part.at, now)}
          </time>
        </p>
      );
    case "text":
      return <p className="th-part th-text">{part.text}</p>;
    case "findings":
      // The label is fixed here, never taken from the card: these are a hint, not a decision.
      return (
        <section className="th-part th-findings" aria-label="Claude's findings">
          <p className="th-findings__label">Claude's findings · not checked by rules</p>
          <ul>
            {part.items.map((item, i) => (
              <li key={i}>
                {item.text}{" "}
                <span className="th-findings__sources">
                  {item.sources.map((s) => `${s.system} ${s.ref}`).join(", ")}
                </span>
              </li>
            ))}
          </ul>
        </section>
      );
    case "action_bar":
      return null; // actions render in the card frame
    default: {
      const unknown = part as { fallback?: string | null };
      return unknown.fallback ? <p className="th-part th-text">{unknown.fallback}</p> : null;
    }
  }
}

/** One line a small tile can show for a part, or null if the part has no short form. */
export function summarize(part: Part, now: number): string | null {
  switch (part.type) {
    case "stat":
      return `${part.label}: ${formatValue(part.value, part.unit)}`;
    case "sparkline":
      return part.points?.length
        ? `${part.label}: ${formatValue(part.points.at(-1), part.unit)}`
        : null;
    case "status_list": {
      const counts = new Map<Status, number>();
      for (const it of part.items) counts.set(it.status, (counts.get(it.status) ?? 0) + 1);
      return (["fail", "warn", "pending", "ok"] as Status[])
        .filter((s) => counts.get(s))
        .map((s) => `${counts.get(s)} ${s}`)
        .join(" · ");
    }
    case "progress":
      return `${part.label}: ${part.done} / ${part.total}`;
    case "countdown":
      return `${part.label} ${relative(part.at, now)}`;
    case "person":
      return `${part.name}, ${part.role}`;
    default:
      return null;
  }
}
