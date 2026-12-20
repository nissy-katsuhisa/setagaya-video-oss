import assert from "node:assert/strict";
import { test } from "node:test";

import { calendarDays } from "../suginami-calendar.mjs";

function daysByDate(cards, options) {
  return Object.fromEntries(calendarDays(cards, options).map((day) => [day.date, day]));
}

test("30 consecutive dates center today in Japan, even when UTC is a day behind", () => {
  const days = calendarDays([], { now: Date.parse("2026-12-07T15:01:00Z") });
  assert.equal(days.length, 30);
  assert.equal(days[0].date, "2026-11-24");
  assert.equal(days[14].date, "2026-12-08");
  assert.equal(days[29].date, "2026-12-23");
  assert.deepEqual(days.filter((day) => day.isToday).map((day) => day.date), ["2026-12-08"]);
});

test("the first day of each batch shows both tasks and the following day shows review", () => {
  const days = daysByDate([], {
    now: Date.parse("2026-12-08T05:00:00Z"), anchor: "2026-12-09",
  });
  for (const date of ["2026-12-09", "2026-12-11", "2026-12-13"]) {
    assert.equal(days[date].production, true);
    assert.equal(days[date].review, true);
  }
  assert.equal(days["2026-12-08"].review, false);
  assert.equal(days["2026-12-10"].production, false);
  assert.equal(days["2026-12-10"].review, true);
});

test("the two-day projection starts after the last registered pair, including a legacy cycle", () => {
  const cards = ["2026-12-09", "2026-12-12"].map((date, i) => ({
    date, posts: [
      { planId: "one-" + i, date },
      { planId: "two-" + i, date: i ? "2026-12-13" : "2026-12-10" },
    ],
  }));
  const days = daysByDate(cards, {
    now: Date.parse("2026-12-12T03:00:00Z"), anchor: "2026-12-09",
  });
  assert.equal(days["2026-12-09"].production, true);
  assert.equal(days["2026-12-12"].production, true);
  assert.equal(days["2026-12-13"].production, false);
  assert.equal(days["2026-12-13"].review, true);
  assert.equal(days["2026-12-14"].production, true);
  assert.equal(days["2026-12-15"].production, false);
});

test("unlinked historical cards do not create planning labels", () => {
  const cards = [{ date: "2026-12-09", posts: [{ date: "2026-12-10", status: "published" }] }];
  const days = calendarDays(cards, { now: Date.parse("2026-12-09T00:00:00Z") });
  assert.ok(days.every((day) => !day.production && !day.review));
});

test("daily production fills the next open date and preserves booked slots", () => {
  const cards = [{ date: "2026-12-20", posts: [
    { planId: "older-one", date: "2026-12-21" }, { planId: "older-two", date: "2026-12-22" },
  ] }, { date: "2026-12-24", cadenceDays: 1, posts: [{ planId: "daily-one", date: "2026-12-24" }] }];
  const days = daysByDate(cards, { now: Date.parse("2026-12-22T02:00:00Z"), dailyFrom: "2026-12-23" });
  assert.equal(days["2026-12-22"].review, true);
  assert.equal(days["2026-12-22"].production, false);
  for (const date of ["2026-12-23", "2026-12-24", "2026-12-25"]) {
    assert.equal(days[date].production, true);
    assert.equal(days[date].review, true);
  }
});
