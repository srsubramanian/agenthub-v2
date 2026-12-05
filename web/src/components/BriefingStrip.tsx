import type { Briefing, OnCallSlot } from "../api/types";

/** One line under the top bar: today's briefing on the left, who is on call on the right. */
export function BriefingStrip({ briefing, onCall }: { briefing: Briefing; onCall: OnCallSlot[] }) {
  return (
    <div className="th-strip">
      <div className="th-strip__brief" aria-label="Briefing">
        <p className="th-strip__headline">{briefing.headline}</p>
        {briefing.detail && <p className="th-strip__detail">{briefing.detail}</p>}
      </div>
      <OnCall slots={onCall} />
    </div>
  );
}

export function OnCall({ slots }: { slots: OnCallSlot[] }) {
  return (
    <div className="th-oncall">
      <span className="th-oncall__label">On call:</span>
      <ul className="th-oncall__list" aria-label="On call">
        {slots.length === 0 && <li>No one on call listed</li>}
        {slots.map((s) => (
          <li key={`${s.role}-${s.person}`}>
            <span className="th-oncall__role">{s.role}</span> {s.person}
          </li>
        ))}
      </ul>
    </div>
  );
}
