import assert from "node:assert/strict";
import { test } from "node:test";

import { calendarDays } from "../suginami-calendar.mjs";

const planned = { planId: "one", title: "通学路", date: "2026-12-09", status: "production" };
const published = {
  planId: "two", title: "公園", date: "2026-12-10", status: "published",
  publishedAt: "2026-12-10T15:30:00Z", checkpoints: { 24: 0 },
};
const cards = [{ date: "2026-12-09", posts: [planned, published] }];

test("the registered cycle and an unconfirmed release time stay visible", () => {
  const days = calendarDays(cards, "2026-12-01", { now: Date.parse("2026-12-09T00:00:00Z") });
  assert.deepEqual(days.get("2026-12-09").map((event) => event.type), ["hypothesis", "production", "publication"]);
  assert.equal(days.get("2026-12-09")[2].status, "公開予定・時刻未確定");
  assert.ok(![...days.values()].flat().some((event) => event.type === "measure" && event.title.includes(planned.title)));
});

test("confirmed release replaces the planned date and the two windows use JST", () => {
  const days = calendarDays(cards, "2026-12-01", { now: Date.parse("2026-12-15T00:00:00Z") });
  assert.deepEqual(days.get("2026-12-10").map((event) => event.type), ["production"]);
  assert.equal(days.get("2026-12-11")[0].hours, "00:30");
  assert.equal(days.get("2026-12-12")[0].status, "実測あり");
  assert.equal(days.get("2026-12-14")[0].status, "欠測");
});

test("a window can cross JST month-end and can overlap a new cycle", () => {
  const release = { ...published, date: "2026-12-30", publishedAt: "2026-12-30T14:30:00Z", checkpoints: {} };
  const crossing = [{ ...cards[0], date: "2026-12-30", posts: [release] }];
  const now = Date.parse("2026-12-31T14:45:00Z");
  const december = calendarDays(crossing, "2026-12-01", { now, anchor: "2026-12-30" });
  const january = calendarDays(crossing, "2027-01-01", { now, anchor: "2026-12-30" });
  assert.equal(december.get("2026-12-31")[0].hours, "23:30〜翌日 03:30");
  assert.equal(december.get("2026-12-31")[0].status, "計測中");
  assert.deepEqual(january.get("2027-01-02").map((event) => event.type), ["hypothesis", "production", "measure"]);
  assert.equal(january.get("2027-01-03")[0].title, "2本目");
});

test("legacy cards and a missing anchor do not turn into planned work", () => {
  const legacy = [{ date: "2026-12-09", posts: [{ date: "2026-12-10", status: "published" }] }];
  assert.equal(calendarDays(legacy, "2026-12-01").size, 0);
});
