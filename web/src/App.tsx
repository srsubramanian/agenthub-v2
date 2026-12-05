import { useCallback, useEffect, useState } from "react";
import { fetchCanvas, pinCard, subscribeLive } from "./api/client";
import type { CanvasSnapshot, Card } from "./api/types";
import { TeamCanvas } from "./components/TeamCanvas";
import "./canvas.css";

export interface AppProps {
  team: string;
  user: string;
  apiBase: string;
}

export function App({ team, user, apiBase }: AppProps) {
  const [snapshot, setSnapshot] = useState<CanvasSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(
    () =>
      fetchCanvas(apiBase, team).then(
        (s) => {
          setSnapshot(s);
          setError(null);
        },
        (e: Error) => setError(e.message),
      ),
    [apiBase, team],
  );

  useEffect(() => {
    load();
    // Live events carry raw cards; the snapshot resolves data refs, so re-read it on change.
    return subscribeLive(apiBase, (event) => {
      const eventTeam = (event.payload as { team?: string }).team;
      if (eventTeam === team) load();
    });
  }, [apiBase, team, load]);

  const onPin = (card: Card) => {
    if (card.id) pinCard(apiBase, card.id, user).catch((e: Error) => setError(e.message));
  };

  return (
    <main className="th-app">
      {error && <p role="alert">Could not load the canvas: {error}</p>}
      {snapshot ? (
        <TeamCanvas snapshot={snapshot} user={user} onPin={onPin} />
      ) : (
        !error && <p className="th-canvas__loading">Loading the canvas…</p>
      )}
    </main>
  );
}
