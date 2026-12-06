const DAY_MS = 86400000;
const HOUR_MS = 3600000;
const JST = "Asia/Tokyo";
const CLOCK = new Intl.DateTimeFormat("ja-JP", {
  timeZone: JST, hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const WEEKDAYS = ["月", "火", "水", "木", "金", "土", "日"];
const TYPES = { hypothesis: "仮説", production: "制作・審査", publication: "公開", measure: "計測" };

function civilDay(iso) {
  if (typeof iso !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null;
  const parsed = Date.parse(iso);
  return Number.isFinite(parsed) && dayKey(parsed) === iso ? parsed : null;
}

function dayKey(utc) {
  return new Date(utc).toISOString().slice(0, 10);
}

function jstDay(instant) {
  return dayKey(instant + 9 * HOUR_MS);
}

function confirmedInstant(value) {
  if (typeof value !== "string" || !/T.*(?:Z|[+-]\d{2}:\d{2})$/i.test(value)) return null;
  const instant = Date.parse(value);
  return Number.isFinite(instant) ? instant : null;
}

function monthStart(day, offset = 0) {
  const month = new Date(day + "T00:00:00Z");
  month.setUTCDate(1);
  month.setUTCMonth(month.getUTCMonth() + offset);
  return month.toISOString().slice(0, 10);
}

function measurementHours(start, end) {
  const duration = jstDay(start) === jstDay(end) ? "" : "翌日 ";
  return CLOCK.format(start) + "〜" + duration + CLOCK.format(end);
}

export function calendarDays(cards, month, { now = Date.now(), anchor = null } = {}) {
  const first = civilDay(monthStart(month));
  const last = civilDay(monthStart(month, 1));
  const output = new Map();
  const registered = new Set();
  const add = (day, type, title, status, hours = "") => {
    const stamp = civilDay(day);
    if (stamp === null || stamp < first || stamp >= last) return;
    if (!output.has(day)) output.set(day, []);
    output.get(day).push({ type, title, status, hours });
  };

  for (const card of cards) {
    const plans = (card.posts || []).filter((plan) => plan.planId);
    if (!plans.length) continue;
    registered.add(card.date);
    add(card.date, "hypothesis", "仮説を1つ決める", "登録済み");
    for (const plan of plans) {
      const published = confirmedInstant(plan.publishedAt);
      const reviewed = plan.status === "ready" || published !== null;
      add(plan.date, "production", plan.title, reviewed ? "審査済み" : "予定");
      if (published === null) {
        add(plan.date, "publication", plan.title, "公開予定・時刻未確定");
        continue;
      }
      add(jstDay(published), "publication", plan.title, "公開済み", CLOCK.format(published));
      for (const checkpoint of [24, 72]) {
        const start = published + checkpoint * HOUR_MS;
        const end = start + 4 * HOUR_MS;
        const status = plan.checkpoints?.[checkpoint] != null
          ? "実測あり"
          : now >= end ? "欠測" : now >= start ? "計測中" : "予定";
        add(jstDay(start), "measure", checkpoint + "時間計測｜" + plan.title,
          status, measurementHours(start, end));
      }
    }
  }

  const anchorDay = civilDay(anchor);
  if (anchorDay !== null) {
    for (let day = Math.max(first - DAY_MS, anchorDay); day < last; day += DAY_MS) {
      if ((day - anchorDay) % (3 * DAY_MS) !== 0 || registered.has(dayKey(day))) continue;
      if (dayKey(day) >= jstDay(now)) {
        add(dayKey(day), "hypothesis", "仮説を1つ決める", "登録前");
        add(dayKey(day), "production", "1本目", "登録前");
      }
      if (dayKey(day + DAY_MS) >= jstDay(now)) {
        add(dayKey(day + DAY_MS), "production", "2本目", "登録前");
      }
    }
  }

  const order = Object.keys(TYPES);
  for (const events of output.values()) {
    events.sort((left, right) => order.indexOf(left.type) - order.indexOf(right.type));
  }
  return output;
}

const STYLES = [
  ":host { display:block; margin-block:1.5rem; color:inherit; }",
  ".controls { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:.65rem 1rem; }",
  "h2,h3,p { margin:0; } h2 { font-size:1.25rem; } h3 { font-size:1.1rem; }",
  ".nav { display:flex; flex-wrap:wrap; gap:.35rem; }",
  "button { font:inherit; font-size:.875rem; cursor:pointer; border:1px solid currentColor; color:inherit; background:transparent; border-radius:.45rem; padding:.3rem .65rem; min-height:2.25rem; }",
  "button:focus-visible { outline:2px solid currentColor; outline-offset:2px; }",
  ".caption { margin-block:.45rem .8rem; font-size:.875rem; }",
  ".grid { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:.25rem; }",
  ".weekday { text-align:center; font-size:.875rem; padding:.25rem; }",
  ".day { border:1px solid color-mix(in srgb,currentColor 24%,transparent); border-radius:.35rem; min-height:4rem; padding:.35rem; }",
  "[aria-current=date] { outline:2px solid currentColor; outline-offset:-2px; }",
  ".date { display:block; font-size:.875rem; font-weight:700; margin-bottom:.25rem; }",
  ".event { border-inline-start:2px solid var(--kind,currentColor); margin-top:.35rem; padding-inline-start:.35rem; overflow-wrap:anywhere; font-size:.875rem; }",
  ".event[data-kind=production] { --kind:#138269; } .event[data-kind=publication] { --kind:#3c73c7; }",
  ".event[data-kind=measure] { --kind:#884cc4; } .event[data-kind=hypothesis] { --kind:#b37618; }",
  ".event small { display:block; font-size:.875rem; margin-top:.1rem; }",
  ".empty { margin-block:.7rem; }",
  "@media (max-width:860px) { .grid { grid-template-columns:minmax(0,1fr); } .weekday,.blank,.day[data-empty] { display:none; } .day { min-height:0; padding:.5rem; } }",
].join("\n");

export function mountReelCalendar(container, cards, { anchor = null, scheduled = false } = {}) {
  const doc = container.ownerDocument;
  const surface = container.shadowRoot || container.attachShadow({ mode: "open" });
  const today = () => jstDay(Date.now());
  let month = monthStart(today());

  function element(tag, content = "", className = "") {
    const node = doc.createElement(tag);
    if (content) node.textContent = content;
    if (className) node.className = className;
    return node;
  }

  const section = element("section");
  section.setAttribute("aria-labelledby", "reel-calendar-title");
  const title = element("h2", "運用カレンダー");
  title.id = "reel-calendar-title";
  const heading = element("h3");
  heading.setAttribute("aria-live", "polite");
  const nav = element("div", "", "nav");
  for (const [label, offset] of [["前月", -1], ["今日", 0], ["翌月", 1]]) {
    const button = element("button", label);
    button.type = "button";
    button.addEventListener("click", () => {
      month = offset ? monthStart(month, offset) : monthStart(today());
      show();
    });
    nav.append(button);
  }
  const controls = element("div", "", "controls");
  controls.append(heading, nav);
  const note = element("p", scheduled ? "日本時間" : "日本時間 ／ 制作・審査の定期実行は準備中", "caption");
  const grid = element("div", "", "grid");
  const empty = element("p", "この月に表示する予定・実績はありません。", "empty");
  section.append(title, note, controls, empty, grid);
  surface.replaceChildren(element("style", STYLES), section);

  function show() {
    const start = new Date(month + "T00:00:00Z");
    heading.textContent = start.getUTCFullYear() + "年" + (start.getUTCMonth() + 1) + "月";
    const events = calendarDays(cards, month, { anchor });
    const cells = WEEKDAYS.map((weekday) => element("span", weekday, "weekday"));
    const offset = (start.getUTCDay() + 6) % 7;
    for (let i = 0; i < offset; i++) cells.push(element("div", "", "blank"));
    const end = civilDay(monthStart(month, 1));
    const current = today();
    for (let day = start.getTime(); day < end; day += DAY_MS) {
      const date = dayKey(day);
      const dayEvents = events.get(date) || [];
      const content = element("div", "", "day");
      if (date === current) content.setAttribute("aria-current", "date");
      if (!dayEvents.length) content.setAttribute("data-empty", "");
      const label = date.slice(8).replace(/^0/, "") + "日（" + WEEKDAYS[(new Date(day).getUTCDay() + 6) % 7] + "）";
      const dayLabel = element("time", label, "date");
      dayLabel.dateTime = date;
      content.append(dayLabel);
      for (const item of dayEvents) {
        const prefix = ["publication", "production"].includes(item.type) ? TYPES[item.type] + "｜" : "";
        const event = element("div", prefix + item.title, "event");
        event.dataset.kind = item.type;
        event.append(element("small", [item.hours, item.status].filter(Boolean).join(" ／ ")));
        content.append(event);
      }
      cells.push(content);
    }
    empty.hidden = events.size !== 0;
    grid.replaceChildren(...cells);
  }

  show();
}
