import type { Briefing, OnCallSlot } from "../api/types";
import type { Lens } from "../canvas/rank";

export function BriefingStrip({
  teamName,
  briefing,
  onCall,
  lens,
  onLens,
}: {
  teamName: string;
  briefing: Briefing;
  onCall: OnCallSlot[];
  lens: Lens;
  onLens: (lens: Lens) => void;
}) {
  return (
    <header className="th-strip">
      <div className="th-strip__team">{teamName}</div>
      <div className="th-strip__brief" aria-label="Briefing">
        <p className="th-strip__headline">{briefing.headline}</p>
        {briefing.detail && <p className="th-strip__detail">{briefing.detail}</p>}
      </div>
      <ul className="th-strip__oncall" aria-label="On call">
        {onCall.length === 0 && <li>No one on call listed</li>}
        {onCall.map((s) => (
          <li key={`${s.role}-${s.person}`}>
            <span className="th-strip__role">{s.role}</span> {s.person}
          </li>
        ))}
      </ul>
      <div className="th-lens" role="group" aria-label="Lens">
        {(
          [
            ["me", "Me"],
            ["team", "My team"],
          ] as const
        ).map(([value, label]) => (
          <button
            key={value}
            type="button"
            className="th-lens__option"
            aria-pressed={lens === value}
            onClick={() => onLens(value)}
          >
            {label}
          </button>
        ))}
      </div>
    </header>
  );
}
