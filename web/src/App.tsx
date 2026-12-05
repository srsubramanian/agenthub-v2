import { ApiBaseContext } from "./api/base";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  addNote,
  askCanvas,
  decideReview,
  editCommand,
  fetchCanvas,
  fetchInbox,
  pinCard,
  setWorkstreamOwner,
  subscribeLive,
  unpinCard,
  type Decision,
  type EditCommand,
} from "./api/client";
import type {
  CanvasEdit,
  CanvasSnapshot,
  Card,
  InboxItem,
  Selection,
  Workstream,
} from "./api/types";
import { ChatBar } from "./components/ChatBar";
import { InboxView, isOpen } from "./components/InboxView";
import { TeamCanvas } from "./components/TeamCanvas";
import { HubNav, TopBar, type View } from "./components/TopBar";
import { useNow } from "./hooks/useNow";
import { useTheme } from "./theme";
import { EditingContext, type Editing } from "./editing/context";
import { withPreview } from "./editing/preview";
import "./canvas.css";

const OUTCOME: Record<Decision, string> = {
  approve: "approved",
  edit: "approved_with_edits",
  reject: "rejected",
};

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
  const [theme, setTheme] = useTheme();
  const [view, setView] = useState<View>("canvas");
  const [inbox, setInbox] = useState<InboxItem[]>([]);
  const [inboxError, setInboxError] = useState<string | null>(null);
  // Decisions the API accepted but that the inbox does not reflect yet (agent-worker reviews).
  const [decided, setDecided] = useState<Record<string, string>>({});
  const now = useNow();

  const loadInbox = useCallback(
    () =>
      fetchInbox(apiBase, user).then(
        (items) => {
          setInbox(items);
          setInboxError(null);
        },
        (e: Error) => setInboxError(e.message),
      ),
    [apiBase, user],
  );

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
    loadInbox();
    // Live events carry raw cards; the snapshot resolves data refs, so re-read it on change.
    return subscribeLive(apiBase, (event) => {
      const eventTeam = (event.payload as { team?: string }).team;
      if (eventTeam === team) load();
      if (event.type.startsWith("inbox") || event.type.startsWith("review")) loadInbox();
    });
  }, [apiBase, team, load, loadInbox]);

  const onDecide = (item: InboxItem, decision: Decision, comment: string | null) =>
    decideReview(apiBase, item.thread_id, user, decision, comment).then((done) => {
      setDecided((d) => ({
        ...d,
        [item.id ?? ""]: done.status === "queued" ? OUTCOME[decision] : done.status,
      }));
      loadInbox();
    });
  const inboxShown = inbox.map((i) =>
    isOpen(i) && decided[i.id ?? ""] ? { ...i, status: decided[i.id ?? ""] } : i,
  );
  const nav = (
    <HubNav
      view={view}
      onView={setView}
      inboxCount={inboxShown.filter(isOpen).length}
      theme={theme}
      onTheme={setTheme}
    />
  );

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
      <main className="th-app" data-theme={theme}>
        {error && <p role="alert">Could not load the canvas: {error}</p>}
        {view === "inbox" ? (
          <div className="th-canvas" data-level="inbox">
            <TopBar teamName={snapshot?.team_name ?? team}>{nav}</TopBar>
            <div className="th-strip">
              <p className="th-strip__headline">Review inbox · @{user}</p>
              <p className="th-strip__detail">
                Agents are read-only: anything that sends, posts, pages, holds a release or rolls
                back waits here for a named approver.
              </p>
            </div>
            <InboxView
              items={inboxShown}
              user={user}
              now={now}
              error={inboxError}
              onDecide={onDecide}
            />
          </div>
        ) : shown ? (
          <EditingContext.Provider value={editing}>
            <TeamCanvas
              snapshot={shown}
              user={user}
              onPin={onPin}
              onAddNote={onAddNote}
              onClaim={owner("claim")}
              onRelease={owner("release")}
              topBarExtra={nav}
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
