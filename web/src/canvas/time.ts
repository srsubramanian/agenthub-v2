/** "in 5h 12m", "3d", "20m ago". Coarse on purpose: the canvas is glanced at, not read. */
export function relative(iso: string, now: number): string {
  const diff = new Date(iso).getTime() - now;
  const mins = Math.round(Math.abs(diff) / 60000);
  let text: string;
  if (mins < 1) text = "now";
  else if (mins < 60) text = `${mins}m`;
  else if (mins < 48 * 60) {
    const h = Math.floor(mins / 60);
    const m = mins % 60;
    text = m ? `${h}h ${m}m` : `${h}h`;
  } else text = `${Math.round(mins / 1440)}d`;
  if (text === "now") return text;
  return diff >= 0 ? `in ${text}` : `${text} ago`;
}

export function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
