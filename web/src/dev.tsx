import { mount } from "./mount";

mount(document.getElementById("team-hub")!, {
  team: "payments-core",
  // Dev host only: ?user=ana.r to see the canvas as someone else.
  user: new URLSearchParams(window.location.search).get("user") ?? "priya.n",
  apiBase: "",
});
