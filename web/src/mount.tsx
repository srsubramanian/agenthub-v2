import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App, type AppProps } from "./App";

/** Micro-frontend entry: the portal shell calls mount() and keeps the returned unmount. */
export function mount(el: HTMLElement, props: AppProps): () => void {
  const root = createRoot(el);
  root.render(
    <StrictMode>
      <App {...props} />
    </StrictMode>,
  );
  return () => root.unmount();
}
