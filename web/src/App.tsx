import { ApiBaseContext } from "./api/base";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  addNote,
  askCanvas,
  editCommand,
  fetchCanvas,
  pinCard,
  setWorkstreamOwner,
  subscribeLive,
  unpinCard,
  type EditCommand,
} from "./api/client";
import type { CanvasEdit, CanvasSnapshot, Card, Selection, Workstream } from "./api/types";
import { ChatBar } from "./components/ChatBar";
import { TeamCanvas } from "./components/TeamCanvas";
import { EditingContext, type Editing } from "./editing/context";
import { withPreview } from "./editing/preview";
import "./canvas.css";

export interface AppProps {
  team: string;
  user: string;
  apiBase: string;
}

export function App({ team, user, apiBase }: AppProps) {
  const [snapshot, setSnapshot] = useState<CanvasSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [asking, setAsking] = useState<Selection | null>(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<CanvasEdit | null>(null);
  const [lastShared, setLastShared] = useState<CanvasEdit | null>(null);

  const load = useCallback(
    () =>
      fetchCanvas(apiBase, team, user).then(
        (s) => {
          setSnapshot(s);
          setError(null);
        },
        (e: Error) => setError(e.message),
      ),
    [apiBase, team, user],
  );

  useEffect(() => {
    load();
    // Live events carry raw cards; the snapshot resolves data refs, so re-read it on change.
    return subscribeLive(apiBase, (event) => {
      const eventTeam = (event.payload as { team?: string }).team;
      if (eventTeam === team) load();
    });
  }, [apiBase, team, load]);

  const fail = (e: Error) => setEditError(e.message);

  const ask = useCallback(
    (request: string, selection: Selection | null) => {
      setBusy(true);
      setEditError(null);
      setLastShared(null);
      // Asking again replaces an unanswered preview: throw the old one away.
      if (pending?.status === "preview") editCommand(apiBase, pending.id!, user, "discard");
      askCanvas(apiBase, team, user, request, selection)
        .then((edit) => {
          setPending(edit);
          setAsking(null);
        }, fail)
        .finally(() => setBusy(false));
    },
    [apiBase, team, user, pending],
  );

  const command = useCallback(
    (edit: CanvasEdit, cmd: EditCommand) => {
      setEditError(null);
      editCommand(apiBase, edit.id!, user, cmd).then((done) => {
        if (pending?.id === done.id) setPending(null);
        setLastShared(cmd === "share" ? done : null);
        load();
      }, fail);
    },
    [apiBase, user, pending, load],
  );

  const editing: Editing = useMemo(
    () => ({
      asking,
      startAsk: (selection) => {
        setEditError(null);
        setAsking(selection);
      },
      cancelAsk: () => setAsking(null),
      submitAsk: (request) => ask(request, asking),
      busy,
      previewIds: new Set(
        pending?.status === "preview" ? (pending.preview ?? []).map((c) => c.id ?? "") : [],
      ),
      share: (id) => command({ id } as CanvasEdit, "share"),
      discard: (id) => command({ id } as CanvasEdit, "discard"),
    }),
    [asking, ask, busy, pending, command],
  );

  const onPin = (card: Card) => {
    if (!card.id) return;
    (card.pinned ? unpinCard : pinCard)(apiBase, card.id, user).then(load, (e: Error) =>
      setError(e.message),
    );
  };
  const onAddNote = (card: Card, text: string) => {
    if (card.id) addNote(apiBase, card.id, user, text).then(load, fail);
  };

  const owner = (command: "claim" | "release") => (ws: Workstream) =>
    setWorkstreamOwner(apiBase, team, ws.id, user, command).then(load, fail);

  const shown = snapshot ? withPreview(snapshot, pending) : null;

  return (
    <ApiBaseContext.Provider value={apiBase}>
      <main className="th-app">
        {error && <p role="alert">Could not load the canvas: {error}</p>}
        {shown ? (
          <EditingContext.Provider value={editing}>
            <TeamCanvas
              snapshot={shown}
              user={user}
              onPin={onPin}
              onAddNote={onAddNote}
              onClaim={owner("claim")}
              onRelease={owner("release")}
              footer={
                <ChatBar
                  busy={busy}
                  pending={pending}
                  lastShared={lastShared}
                  myEdits={snapshot?.my_edits ?? []}
                  error={editError}
                  onAsk={(request) => ask(request, null)}
                  onKeep={(e) => command(e, "keep")}
                  onShare={(e) => command(e, "share")}
                  onDiscard={(e) => command(e, "discard")}
                  onUndo={(e) => command(e, "undo")}
                  onDismiss={() => {
                    setPending(null);
                    setLastShared(null);
                  }}
                />
              }
            />
          </EditingContext.Provider>
        ) : (
          !error && <p className="th-canvas__loading">Loading the canvas…</p>
        )}
      </main>
    </ApiBaseContext.Provider>
  );
}
