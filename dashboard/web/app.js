"use strict";

const { videos, files, observedAt } = window.councilCatalog;
const main = document.querySelector("#content");
const modal = document.querySelector("#viewer");
const modalTitle = document.querySelector("#viewer-title");
const modalPath = document.querySelector("#viewer-path");
const modalBody = document.querySelector("#viewer-content");
const closeButton = document.querySelector(".close-button");
const routes = { dashboard: "ダッシュボード", data: "保存データ" };
const videoPageSize = 12;

function node(tag, className, ...content) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  element.append(...content);
  return element;
}

function link(text, destination, className = "text-link") {
  const a = node("a", className, text);
  a.href = destination;
  return a;
}

function external(text, destination, className) {
  const a = link(text, destination, className);
  a.target = "_blank";
  a.rel = "noopener noreferrer";
  return a;
}

function button(text, className, handle) {
  const btn = node("button", className, text);
  btn.type = "button";
  btn.addEventListener("click", handle);
  return btn;
}

function minuteStamp(duration) {
  const seconds = Math.round(duration);
  return Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
}

function naturalDate(date) {
  const [year, month, day] = String(date).slice(0, 10).split("-");
  return year + "年" + Number(month) + "月" + Number(day) + "日";
}

function header(title, subhead) {
  const section = node("header", "page-header", node("h1", "", title));
  if (subhead) section.append(node("p", "", subhead));
  return section;
}

function videoCard(video) {
  const image = node("img");
  image.src = video.poster;
  image.alt = "";
  image.loading = "lazy";
  const play = node("span", "play");
  play.setAttribute("aria-hidden", "true");
  const length = node("span", "duration", minuteStamp(video.duration));
  const description = node("div", "video-info", node("span", "category", video.category),
    node("strong", "", video.title), node("span", "question", video.question));
  const item = button("", "video-card", () => viewVideo(video));
  item.setAttribute("aria-label", video.title + "を再生");
  item.replaceChildren(node("div", "cover", image, play, length), description);
  return item;
}

function overview() {
  const steps = ["情報取得", "分野分け", "論点整理", "ペルソナ作成", "構成案作成", "動画制作"];
  const flow = node("ol", "flow", ...steps.map(step => node("li", "flow-stage", step)));
  flow.tabIndex = 0;
  flow.setAttribute("aria-label", "制作フローの手順");
  const heading = node("h2", "section-heading", "完成動画");
  heading.id = "completed-videos";
  const section = node("section", "", heading);
  section.setAttribute("aria-labelledby", heading.id);
  if (!videos.length) {
    section.append(node("p", "empty", "登録された動画がありません。"));
  } else {
    const gallery = node("div", "gallery", ...videos.slice(0, videoPageSize).map(videoCard));
    gallery.id = "video-gallery";
    section.append(gallery);
    if (videos.length > videoPageSize) {
      let displayed = videoPageSize;
      const more = button("もっと見る", "secondary more-button", () => {
        const cards = videos.slice(displayed, displayed + videoPageSize).map(videoCard);
        gallery.append(...cards);
        displayed += cards.length;
        cards[0].focus({ preventScroll: true });
        if (displayed === videos.length) more.parentElement.remove();
      });
      more.setAttribute("aria-controls", gallery.id);
      section.append(node("div", "gallery-footer", more));
    }
  }
  return [
    header("ダッシュボード"),
    flow,
    section,
  ];
}

function showDialog(title, kind, body, path = null) {
  modalTitle.textContent = title;
  modal.dataset.kind = kind;
  modalPath.hidden = path === null;
  modalPath.replaceChildren(...(path ? [path] : []));
  modalBody.replaceChildren(body);
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
  modalBody.scrollTop = 0;
  closeButton.focus({ preventScroll: true });
}

function videoPath(url) {
  const field = node("input", "video-path-value");
  field.id = "video-path-value";
  field.type = "text";
  field.readOnly = true;
  field.value = url;
  field.title = url;
  const label = node("label", "video-path-label", "動画パス");
  label.htmlFor = field.id;
  const feedback = node("span", "copy-feedback");
  feedback.setAttribute("role", "status");
  const copy = button("", "copy-button", async () => {
    let copied = false;
    try {
      await navigator.clipboard.writeText(url);
      copied = true;
    } catch {
      if (!modal.open) return;
      field.focus();
      field.select();
      try { copied = document.execCommand("copy"); } catch { /* The path remains selected. */ }
      if (copied) copy.focus();
    }
    feedback.textContent = copied ? "コピーしました" : "パスを選択しました";
    copy.dataset.copied = String(copied);
  });
  copy.title = "動画パスをコピー";
  copy.setAttribute("aria-label", "動画パスをコピー");
  const symbol = node("span", "copy-symbol");
  symbol.setAttribute("aria-hidden", "true");
  copy.replaceChildren(symbol);
  return node("div", "video-path-row", label, field, node("div", "copy-action", copy, feedback));
}

function videoDetail(label, value) {
  const description = node("dd");
  if (Array.isArray(value) && value.length) {
    description.append(node("ol", "video-outline", ...value.map(step => node("li", "", step))));
  } else {
    description.textContent = typeof value === "string" && value ? value : "—";
  }
  return node("div", "video-detail-row", node("dt", "", label), description);
}

function viewVideo(item) {
  const url = new URL(item.url, document.baseURI).href;
  const player = node("video");
  player.src = url;
  player.controls = true;
  player.playsInline = true;
  player.preload = "metadata";
  player.setAttribute("aria-label", item.title);

  const status = node("p", "error-text", "動画の読み込みに失敗しました。 ",
    external("動画ファイルを開く", url));
  status.hidden = true;
  player.addEventListener("error", () => { status.hidden = false; });
  const video = node("section", "video-player-panel", node("div", "playback", player), status);
  video.setAttribute("aria-label", "動画プレーヤー");

  const meta = [item.date ? naturalDate(item.date) : "", item.speaker].filter(Boolean).join(" ・ ");
  const summary = node("section", "video-summary", node("h2", "video-title", item.title));
  if (meta) summary.append(node("p", "video-meta", meta));
  summary.append(node("dl", "video-details",
    videoDetail("分野", item.category),
    videoDetail("論点", item.issue || item.question),
    videoDetail("ペルソナ", item.persona),
    videoDetail("構成案", item.outline)));
  const board = files.find(file => file.id === item.board);
  if (board) summary.append(button("構成書を開く", "secondary", () => viewDocument(board)));

  showDialog(item.title, "video", node("div", "video-detail-layout", video, summary), videoPath(url));
  player.play().catch(() => { /* The native controls support manual playback. */ });
}

function searchBox(label, event) {
  const field = node("input", "search");
  field.type = "search";
  field.autocomplete = "off";
  field.placeholder = label;
  field.setAttribute("aria-label", label);
  field.addEventListener("input", event);
  return field;
}

function match(query, fields) {
  const normalize = value => String(value ?? "").normalize("NFKC").toLocaleLowerCase("ja");
  return normalize(query).trim().split(/\s+/u).every(term =>
    fields.some(value => normalize(value).includes(term)));
}

function table(headers, rows) {
  const head = node("thead", "", node("tr", "", ...headers.map(([title, className]) => {
    const th = node("th", className, title);
    th.scope = "col";
    return th;
  })));
  return node("table", "", head, node("tbody", "", ...rows));
}

function fileRow(file) {
  const details = [
    file.detail,
    file.count !== undefined ? file.count.toLocaleString("ja") + "件" : "",
    file.date ? naturalDate(file.date) + " ・ " + minuteStamp(file.duration) : "",
  ].filter(Boolean).join(" ・ ");
  const title = node("td", "", node("span", "datatitle", file.title));
  if (details) title.append(node("div", "subtext", details));
  const control = file.external
    ? external("公式録画 ↗", file.external, "action")
    : button("開く", "action", () => viewDocument(file));
  control.setAttribute("aria-label", file.title + (file.external ? "の公式録画を開く" : "を開く"));
  return node("tr", "", title, node("td", "nowrap", file.group),
    node("td", "file-format", file.format), node("td", "", control));
}

function storage() {
  const frame = node("div", "data-frame");
  const groups = ["すべて", ...new Set(files.map(file => file.group))];
  let current = "すべて";
  const filters = node("div", "filters");
  const search = searchBox("資料名で検索", refresh);
  for (const group of groups) {
    const option = button(group, "filter", () => {
      current = group;
      refresh();
    });
    option.dataset.group = group;
    filters.append(option);
  }

  function refresh() {
    for (const btn of filters.children) btn.setAttribute("aria-pressed", btn.dataset.group === current);
    const selected = files.filter(file => (current === "すべて" || current === file.group)
      && match(search.value, [file.title, file.detail, file.group, file.format]));
    if (selected.length === 0) {
      frame.replaceChildren(node("p", "empty", "該当する資料がありません。"));
      return;
    }
    frame.replaceChildren(table([["資料名"], ["分類"], ["形式", "file-format"], ["操作"]], selected.map(fileRow)));
  }
  refresh();
  return [
    header("保存データ", observedAt ? "収集台帳の記録時点 " + naturalDate(observedAt) : "このプロジェクトに登録された資料。"),
    node("div", "tools", filters, search), frame,
    node("footer", "map-credit", "地図アイコン ",
      external("© OpenStreetMap contributors", "https://www.openstreetmap.org/copyright"))
  ];
}

function download(file) {
  const a = link(file.format + "を保存", file.url, "secondary");
  a.download = "";
  return a;
}

function csvPreview(file) {
  const frame = node("div", "csv-frame");
  const label = node("span", "");
  const previous = button("前へ", "secondary", () => { page -= 1; refresh(); });
  const next = button("次へ", "secondary", () => { page += 1; refresh(); });
  let page = 0;
  const size = 20;
  const search = searchBox("台帳の中を検索", () => { page = 0; refresh(); });
  const entries = Object.entries(file.columns);

  function refresh() {
    const selected = file.rows.filter(row => match(search.value, Object.values(row)));
    const total = Math.ceil(selected.length / size);
    label.textContent = selected.length ? (page + 1) + " / " + total + " ページ" : "0件";
    previous.disabled = page === 0;
    next.disabled = page + 1 >= total;
    if (!selected.length) {
      frame.replaceChildren(node("p", "empty", "該当する行がありません。"));
      return;
    }
    const rows = selected.slice(page * size, (page + 1) * size).map(row => node("tr", "",
      ...entries.map(([field]) => node("td", field.endsWith("_date") ? "nowrap" : "",
        /^https?:\/\//i.test(row[field]) ? external("公式 ↗", row[field], "text-link") : (row[field] || "–")))));
    frame.replaceChildren(table(entries.map(([, title]) => [title]), rows));
    frame.scrollTop = 0;
  }
  refresh();
  return node("div", "", node("div", "tools", search, download(file)), frame,
    node("div", "dialog-controls", node("span", "", file.count.toLocaleString("ja") + "件"),
      node("div", "pagination", previous, label, next)));
}

function appendInline(container, text) {
  const markup = /\[([^\]]+)\]\(([^)]+)\)|\*\*([^*]+)\*\*|`([^`]+)`/g;
  let start = 0;
  for (const part of text.matchAll(markup)) {
    container.append(text.slice(start, part.index));
    if (part[1]) {
      container.append(/^https?:\/\//i.test(part[2]) ? external(part[1], part[2]) : part[1]);
    } else {
      container.append(part[3] ? node("strong", "", part[3]) : node("code", "", part[4]));
    }
    start = part.index + part[0].length;
  }
  container.append(text.slice(start));
  return container;
}

function markdown(text) {
  const doc = node("article", "document");
  const lines = text.trim().split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i].trim();
    if (!line) continue;
    if (i === 0 && line.startsWith("# ")) continue;
    if (line.startsWith("|") && /^\|\s*[:\-]/.test(lines[i + 1] ?? "")) {
      const cells = s => s.trim().replace(/^\||\|$/g, "").split("|").map(value => value.trim());
      const columns = cells(line).map(value => [value]);
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        rows.push(node("tr", "", ...cells(lines[i]).map(text => appendInline(node("td"), text))));
        i += 1;
      }
      i -= 1;
      doc.append(node("div", "data-frame", table(columns, rows)));
    } else if (line.startsWith("#")) {
      doc.append(appendInline(node("h3"), line.replace(/^#+\s*/, "")));
    } else {
      doc.append(appendInline(node("p"), line));
    }
  }
  return doc;
}

function viewDocument(file) {
  if (modal.open) modalBody.querySelector("video")?.pause();
  if (file.columns) {
    showDialog(file.title, "document", csvPreview(file));
    return;
  }
  const content = file.format === "MD" ? markdown(file.text)
    : node("article", "document", node("pre", "", file.text));
  showDialog(file.title, "document", node("div", "", node("div", "file-actions", download(file)), content));
}

function renderPage(focus = false) {
  const slug = location.hash.slice(1);
  const route = Object.hasOwn(routes, slug) ? slug : "dashboard";
  if (modal.open) modal.close();
  for (const a of document.querySelectorAll("nav a")) {
    if (a.dataset.page === route) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  const content = route === "data" ? storage() : overview();
  main.replaceChildren(node("div", "shell", ...content));
  document.title = routes[route] + " | 丸見え世田谷区議会";
  if (focus) {
    main.focus({ preventScroll: true });
    scrollTo(0, 0);
  }
}

closeButton.addEventListener("click", () => modal.close());
modal.addEventListener("close", () => {
  modalBody.querySelector("video")?.pause();
  modalBody.replaceChildren();
  modalPath.replaceChildren();
});
document.querySelector(".skip").addEventListener("click", event => {
  event.preventDefault();
  main.focus();
});
window.addEventListener("hashchange", () => renderPage(true));
renderPage();
