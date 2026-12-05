import { useEffect, useState } from "react";
import { fetchCards, subscribeLive } from "./api/client";
import type { Card } from "./api/types";
import { Canvas } from "./components/Canvas";

export interface AppProps {
  team: string;
  user: string;
  apiBase: string;
}

export function App({ team, apiBase }: AppProps) {
  const [cards, setCards] = useState<Card[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchCards(apiBase, team).then(setCards, (e: Error) => setError(e.message));
    return subscribeLive(apiBase, (event) => {
      if (event.type !== "card.upserted") return;
      const card = event.payload as unknown as Card;
      if (card.team !== team) return;
      setCards((prev) => [...prev.filter((c) => c.id !== card.id), card]);
    });
  }, [apiBase, team]);

  return (
    <main className="th-app">
      <header className="th-app__header">
        <h2>{team}</h2>
      </header>
      {error ? <p role="alert">Could not load the canvas: {error}</p> : <Canvas cards={cards} />}
    </main>
  );
}
