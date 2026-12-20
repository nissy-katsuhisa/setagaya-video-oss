const DAY_MS = 86400000;
const JST_OFFSET_MS = 9 * 3600000;
const WINDOW_DAYS = 30;
const DAYS_BEFORE_TODAY = 14;
const CYCLE_DAYS = 2;
const WEEKDAYS = ["月", "火", "水", "木", "金", "土", "日"];
const LABELS = {
  production: "仮説・動画作成",
  review: "審査・予約",
};

function dateKey(stamp) {
  return new Date(stamp).toISOString().slice(0, 10);
}

function civilDay(value) {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const day = Date.parse(value);
  return Number.isFinite(day) && dateKey(day) === value ? day : null;
}

export function calendarDays(cards, { now = Date.now(), anchor = null, dailyFrom = null } = {}) {
  const today = civilDay(dateKey(now + JST_OFFSET_MS));
  const first = today - DAYS_BEFORE_TODAY * DAY_MS;
  const last = first + WINDOW_DAYS * DAY_MS;
  const days = new Map();
  for (let day = first; day < last; day += DAY_MS) {
    days.set(day, { date: dateKey(day), isToday: day === today, production: false, review: false });
  }

  function mark(day, type) {
    if (days.has(day)) days.get(day)[type] = true;
  }

  let latest = null;
  let dailyStart = civilDay(dailyFrom);
  const reserved = new Set();
  for (const card of cards) {
    const plans = (card.posts || []).filter((plan) => plan?.planId);
    const cycle = civilDay(card.date);
    if (!plans.length || cycle === null) continue;
    if (card.cadenceDays === 1) {
      dailyStart = dailyStart === null ? cycle : Math.min(dailyStart, cycle);
    } else {
      latest = latest === null ? cycle : Math.max(latest, cycle);
    }
    mark(cycle, "production");
    for (const plan of plans) {
      const planned = civilDay(plan.date);
      reserved.add(planned);
      mark(planned, "review");
    }
  }

  const configuredStart = civilDay(anchor);
  const pivot = latest === null ? configuredStart : Math.max(latest, configuredStart ?? latest);
  if (pivot !== null) {
    const earliest = latest === null ? pivot : Math.max(pivot, latest + CYCLE_DAYS * DAY_MS);
    for (let day = Math.max(today, pivot); day < Math.min(last, dailyStart ?? last); day += DAY_MS) {
      mark(day, "review");
      if (day >= earliest && (day - pivot) % (CYCLE_DAYS * DAY_MS) === 0 && !reserved.has(day)) {
        mark(day, "production");
      }
    }
  }
  if (dailyStart !== null) {
    for (let day = Math.max(today, dailyStart); day < last; day += DAY_MS) {
      mark(day, "review");
      if (!reserved.has(day)) mark(day, "production");
    }
  }
  return [...days.values()];
}

const STYLES = [
  ":host { display:block; margin-block:1.25rem; color:inherit; }",
  "table { table-layout:fixed; width:100%; border-collapse:separate; border-spacing:0; }",
  "th,td { box-sizing:border-box; text-align:start; }",
  "th { padding:.35rem .4rem; font-size:.875rem; font-weight:600; }",
  "td { height:4rem; vertical-align:top; padding:.35rem .4rem; border:1px solid color-mix(in srgb,currentColor 18%,transparent); }",
  "td:empty { border-color:transparent; }",
  "td[aria-current=date] { outline:2px solid currentColor; outline-offset:-2px; }",
  "time { display:block; font-size:.875rem; font-weight:650; font-variant-numeric:tabular-nums; }",
  ".event { display:block; margin-top:.28rem; padding:.14rem .2rem; border-radius:.25rem; line-height:1.25; font-size:.875rem; overflow-wrap:anywhere; }",
  ".production { color:#433070; background:#ede6fb; }",
  ".review { color:#154c43; background:#e0f3ed; }",
  "@media (max-width:560px) { th,td { padding-inline:.17rem; } td { height:3.25rem; } .event { padding-inline:.12rem; } }",
].join("\n");

export function mountReelCalendar(container, cards, options = {}) {
  const doc = container.ownerDocument;
  const surface = container.shadowRoot || container.attachShadow({ mode: "open" });
  const days = calendarDays(cards, options);

  function element(tag, content = "") {
    const node = doc.createElement(tag);
    if (content) node.textContent = content;
    return node;
  }

  const table = element("table");
  table.setAttribute("aria-label", "運用カレンダー");
  const header = table.createTHead().insertRow();
  for (const weekday of WEEKDAYS) {
    const cell = element("th", weekday);
    cell.scope = "col";
    header.append(cell);
  }

  const body = table.createTBody();
  const offset = (new Date(days[0].date).getUTCDay() + 6) % 7;
  const rows = Math.ceil((offset + days.length) / WEEKDAYS.length);
  for (let week = 0; week < rows; week++) {
    const row = body.insertRow();
    for (let column = 0; column < WEEKDAYS.length; column++) {
      const cell = row.insertCell();
      const day = days[week * WEEKDAYS.length + column - offset];
      if (!day) continue;
      if (day.isToday) cell.setAttribute("aria-current", "date");
      const date = new Date(day.date);
      const label = element("time", (date.getUTCMonth() + 1) + "/" + date.getUTCDate());
      label.dateTime = day.date;
      cell.append(label);
      for (const [kind, name] of Object.entries(LABELS)) {
        if (!day[kind]) continue;
        const event = element("span", name);
        event.className = "event " + kind;
        cell.append(event);
      }
    }
  }

  surface.replaceChildren(element("style", STYLES), table);
}
