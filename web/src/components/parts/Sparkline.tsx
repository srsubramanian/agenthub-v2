const W = 120;
const H = 28;

export function Sparkline({
  points,
  threshold,
  label,
}: {
  points: number[];
  threshold?: number | null;
  label: string;
}) {
  if (points.length < 2) return null;
  const values = threshold === null || threshold === undefined ? points : [...points, threshold];
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const x = (i: number) => (i / (points.length - 1)) * W;
  const y = (v: number) => H - 2 - ((v - min) / span) * (H - 4);
  const d = points.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join("");
  return (
    <svg
      className="th-sparkline"
      viewBox={`0 0 ${W} ${H}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={`${label}, from ${points[0]} to ${points.at(-1)}`}
    >
      {threshold !== null && threshold !== undefined && (
        <line
          className="th-sparkline__threshold"
          x1={0}
          x2={W}
          y1={y(threshold)}
          y2={y(threshold)}
        />
      )}
      <path className="th-sparkline__line" d={d} />
    </svg>
  );
}
