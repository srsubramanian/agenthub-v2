import { AREAS, card } from "../test/fixtures";
import { layoutCanvas, rankCards } from "./rank";

const team = { lens: "team" as const, user: "sam.k" };
const me = { lens: "me" as const, user: "sam.k" };

test("team lens ranks by urgency, pinned first", () => {
  const cards = [
    card({ id: "a", urgency: 30 }),
    card({ id: "b", urgency: 80 }),
    card({ id: "c", urgency: 10, pinned: true }),
  ];
  expect(rankCards(cards, team).map((c) => c.id)).toEqual(["c", "b", "a"]);
});

test("me lens lifts my cards without hiding others", () => {
  const cards = [
    card({ id: "theirs", urgency: 60 }),
    card({ id: "mine", urgency: 50, owner: "sam.k" }),
  ];
  expect(rankCards(cards, me).map((c) => c.id)).toEqual(["mine", "theirs"]);
  expect(rankCards(cards, team).map((c) => c.id)).toEqual(["theirs", "mine"]);
});

test("acknowledged cards drop", () => {
  const cards = [card({ id: "a", urgency: 60 }), card({ id: "b", urgency: 50 })];
  const ranked = rankCards(cards, { ...team, acknowledged: new Set(["a"]) });
  expect(ranked[0].id).toBe("b");
});

test("layout picks one hero, puts its area first and calm areas in the rail", () => {
  const layout = layoutCanvas(
    AREAS,
    [
      card({ id: "rel", area: "changes", urgency: 88 }),
      card({ id: "ci", area: "pipelines", urgency: 70 }),
      card({ id: "jobs", area: "data_jobs", urgency: 8 }),
    ],
    team,
  );
  expect(layout.hero?.id).toBe("rel");
  expect(layout.active.map((g) => g.area.id)).toEqual(["changes", "pipelines"]);
  expect(layout.quiet).toHaveLength(8);
  expect(layout.quiet[0].area.id).toBe("data_jobs");
});

test("no hero when everything is calm", () => {
  expect(layoutCanvas(AREAS, [card({ urgency: 5 })], team).hero).toBeNull();
});
