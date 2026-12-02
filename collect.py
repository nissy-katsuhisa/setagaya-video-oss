"""Collect public Setagaya council materials in one manual run."""
from __future__ import annotations

import argparse
import base64
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
from urllib.parse import parse_qs, urldefrag, urljoin, urlsplit

from bs4 import BeautifulSoup
from pypdf import PdfReader
import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from collect_media import cached_video, media_url, save_video

ROOT = Path(__file__).resolve().parent
CITY = "https://www.city.setagaya.lg.jp"
ARCHIVE = "https://setagaya-city.stream.jfit.co.jp"
QUICK = "https://bn-setagaya-city.stream.jfit.co.jp"
VOICES = "https://kugi.city.setagaya.tokyo.jp/voices/CGI/voiweb.exe"
HOSTS = {urlsplit(url).hostname for url in (CITY, ARCHIVE, QUICK, VOICES)}
SESSION = re.compile(r"令和\s*(元|\d+)年\s*第\s*(\d+)回\s*(?:区議会)?\s*(定例会|臨時会)")
YEAR = re.compile(r"令和\s*(元|\d+)年")
MONTH_DAY = re.compile(r"(\d+)月\s*(\d+)日")
ITEM = re.compile(r"^(\d+)\s*[.．]\s*(.+)")
SUBITEM = re.compile(r"^\((\d+)\)\s*(.+)")
JST = timezone(timedelta(hours=9))


def normalize(text):
    return unicodedata.normalize("NFKC", text)


def gregorian(number):
    return 2018 + (1 if number == "元" else int(number))


def session_key(text):
    match = SESSION.search(normalize(text))
    return (gregorian(match[1]), int(match[2]), match[3]) if match else None


def year_for(text):
    match = YEAR.search(normalize(text))
    return gregorian(match[1]) if match else None


def date_for(year, text):
    match = MONTH_DAY.search(normalize(text))
    return date(year, int(match[1]), int(match[2])).isoformat() if year and match else None


def official(url, allow_media=False):
    parts = urlsplit(url)
    return (parts.scheme == "https" and not parts.username and not parts.password and
            (parts.hostname in HOSTS or allow_media and media_url(url)))


def query(url, name):
    return parse_qs(urlsplit(url).query).get(name, [""])[0]


def plain(tag):
    return tag.get_text(" ", strip=True) if tag else ""


def links(soup, base):
    for a in soup.select("a[href]") if soup else ():
        link = urljoin(base, a["href"])
        if link.startswith("http://kugi.city.setagaya.tokyo.jp/"):
            link = "https:" + link[5:]
        if official(link):
            yield urldefrag(link)[0], plain(a)


def decode_html(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp932", errors="replace")


def write_bytes(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        tmp = Path(handle.name)
    try:
        tmp.write_bytes(content)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path, data):
    write_bytes(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def write_csv(path, rows, fields):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    write_bytes(path, stream.getvalue().encode("utf-8-sig"))


class Library:
    def __init__(self, root):
        self.root = root
        self.stamp = datetime.now(JST).isoformat(timespec="seconds")
        self.sources = {}
        self.errors = []
        self.responses = {}
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "SetagayaCouncilCollector/1.0"
        retry = Retry(total=2, backoff_factor=.3, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods={"GET"}, respect_retry_after_header=False, raise_on_status=False)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))

    def request(self, url, *, stream=False, headers=None, allow_media=False):
        for _ in range(6):
            if not official(url, allow_media):
                raise ValueError("公式配信元以外のURLです")
            response = self.session.get(url, stream=stream, headers=headers, timeout=(10, 60),
                                        allow_redirects=False)
            if not response.is_redirect:
                try:
                    response.raise_for_status()
                except requests.RequestException:
                    response.close()
                    raise
                return response
            url = urljoin(url, response.headers["Location"])
            response.close()
        raise ValueError("リダイレクトが多すぎます")

    def fetch(self, url, kind, format="html", title=""):
        if url in self.responses:
            return self.responses[url]
        try:
            with self.request(url) as response:
                data = response.content
            if format == "pdf":
                if not data.startswith(b"%PDF"):
                    raise ValueError("PDF形式を確認できません")
                value = None
            elif format == "json":
                value = json.loads(data)
            else:
                value = BeautifulSoup(decode_html(data), "html.parser")
            sha = hashlib.sha256(data).hexdigest()
            artifact = f"sources/{sha}.{format}"
            target = self.root / artifact
            if not target.is_file():
                write_bytes(target, data)
            row = dict(kind=kind, title=title or (plain(value.title) if format == "html" else ""),
                       official_url=url, artifact=artifact, sha256=sha, bytes=len(data), fetched_at=self.stamp)
            self.sources[url] = row
            if format != "json":
                try:
                    text = ("\n\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(data)).pages)
                            if format == "pdf" else (value.select_one("#tmp_contents") or value).get_text("\n", strip=True))
                    row["text"] = f"sources/{sha}.txt"
                    if not (self.root / row["text"]).is_file():
                        write_bytes(self.root / row["text"], (text + "\n").encode("utf-8"))
                except Exception:
                    self.errors.append(dict(kind=kind, url=url, reason="本文の抽出に失敗しました"))
            self.responses[url] = value
            return value
        except (requests.RequestException, ValueError, OSError) as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            self.errors.append(dict(kind=kind, url=url, reason=f"HTTP {status}" if status else str(exc)))
            return None


def question_items(lines):
    current = None
    items = []
    for line in lines:
        text = normalize(line)
        item, sub = ITEM.match(text), SUBITEM.match(text)
        if item:
            current = (item[2], [])
            items.append(current)
        elif current and sub:
            current[1].append(sub[2])
    for heading, children in items:
        for entry in children or [heading]:
            yield entry, heading if children else ""


def agenda(soup, url):
    """Use the official heading and parent/subitem structure as editorial.py does."""
    rows = []
    content = soup.select_one("#tmp_contents")
    for heading in content.find_all("h3") if content else ():
        speaker = plain(heading)
        match = re.match(r"^《(代表質問|一般質問)", speaker)
        if not match:
            continue
        anchor = heading.find_previous("a", id=True)
        source = url + ("#" + anchor["id"] if anchor else "")
        lines = []
        for node in heading.next_siblings:
            if node.name in {"h2", "h3", "h4"}:
                break
            if node.name == "p":
                lines.append(plain(node))
        for entry, parent in question_items(lines):
            rows.append(dict(kind=match[1], speaker=speaker, question=entry, parent=parent, official_url=source))
    return rows


def question_key(period, row):
    def compact(text):
        return re.sub(r"\s+", "", normalize(text))

    speaker = re.sub(r"^《[^》]+》\s*|【[^】]+】", "", row["speaker"]).strip()
    kind = row["kind"].removeprefix("本会議").strip()
    return period, kind, compact(speaker).removesuffix("議員"), compact(row["question"])


def dated_rows(dl, year):
    day = None
    for node in dl.find_all(["dt", "dd"], recursive=False) if dl else ():
        if node.name == "dt":
            day = date_for(year, plain(node))
        elif day:
            yield day, node


def recording_rows(soup, url, day, kind, group):
    for row in soup.select(".vod-result__col") if soup else ():
        listing = row.select_one("a[href*='play_vod']")
        if not listing:
            continue
        link = urljoin(url, listing["href"])
        rid = query(link, "inquiry_id")
        if official(link) and rid.isascii() and rid.isdigit():
            name = row.select_one(".vod-result__item--name")
            topics = row.select_one(".vod-result__item--text")
            yield dict(id=f"{group}-{rid}", recording_id=rid, date=day, type=group, kind=kind,
                       speaker=name.get_text("\n", strip=True).split("\n")[-1] if name else "",
                       topics=topics.get_text("\n", strip=True) if topics else "", official_url=link)


def minutes_index(soup):
    for node in soup.select("a[href*='FINO=']") if soup else ():
        args = parse_qs(urlsplit(node["href"]).query, encoding="cp932")
        fino = args.get("FINO", [""])[0]
        heading = args.get("TITL_SUBT", [""])[0]
        if fino.isascii() and fino.isdigit() and "定例会" in heading:
            day = date_for(year_for(heading), heading)
            if day:
                yield day, fino


def speech_label(first_line):
    if first_line[:1] not in {"○", "◎", "◆", "◇", "●", "◯"}:
        return "", ""
    heading = first_line[1:].lstrip()
    named = re.match(r"([^（(]+)[（(]([^）)]+)[）)]", heading)
    if named and not re.search(r"\s", named[1].strip()):
        name = re.match(r"(.+?)\s*(議員|委員|議長|区長)$", named[2].strip())
        if name:
            return name[1].strip(), name[2] if named[1].strip().endswith("番") else named[1].strip()
        return named[2].strip(), named[1].strip()
    fields = heading.split(maxsplit=2)
    return (fields[0], fields[1]) if len(fields) >= 2 else ("", "")


def formal_speeches(soup, day, fino, base):
    anchors = soup.find_all("a", attrs={"name": re.compile(r"^HUID\d+$")})
    for anchor in anchors:
        huid = anchor["name"][4:]
        parts = []
        for node in anchor.next_elements:
            if getattr(node, "name", None) == "a" and re.match(r"^HUID\d+$", node.get("name", "")):
                break
            if getattr(node, "name", None) == "script":
                continue
            if isinstance(node, str) and node.parent.name not in {"script", "style"} and node.strip():
                parts.append(node.strip())
        text = "\n".join(parts)
        speaker, role = speech_label(parts[0] if parts else "")
        yield dict(date=day, fino=fino, huid=huid, speaker=speaker, role=role, text=text,
                   official_url=f"{base}&HUID={huid}#HUID{huid}")


def get_recording(lib, recording):
    link = recording["official_url"]
    page = lib.fetch(link, "録画プレーヤー")
    data = page.select_one("#bm_data") if page else None
    if not data:
        raise ValueError("公式プレーヤーの配信情報がありません")
    config = json.loads(base64.b64decode(data.get_text(strip=True)))
    endpoint = urljoin(link, config["playerSetting"]["source"])
    streams = lib.fetch(endpoint, "公式配信設定", "json")
    for stream in streams if isinstance(streams, list) else []:
        if stream.get("StreamingProtocol", "").lower() == "mp4":
            url = urljoin(link, stream["Source"])
            if media_url(url):
                return save_video(lib, recording, url)
    raise ValueError("公式プレーヤーに保存できるMP4が見つかりません")


def gather(lib, days, requested):
    city_link = f"{CITY}/gikai/index.html"
    results_link = f"{CITY}/gikai/teirei/11604.html"
    archive_link = f"{ARCHIVE}/?tpl=gikai_list&kaigi_id=1"
    news = lib.fetch(city_link, "区議会トップ")
    lib.fetch(f"{CITY}/02030/31203.html", "会議日程")
    city_links = dict(links(news, city_link))
    results = lib.fetch(results_link, "定例会の結果一覧")
    city_links.update(links(results, results_link))
    archive = lib.fetch(archive_link, "議員別録画一覧")
    archives = {session_key(title): link for link, title in links(archive, archive_link)
                if query(link, "tpl") == "gikai_days_list" and session_key(title)}
    period_keys = set(archives) | {session_key(title) for title in city_links.values() if session_key(title)}
    latest = max((key for key in period_keys if key[2] == "定例会"), default=None)
    if not days and latest is None:
        raise ValueError("最新定例会を判定できませんでした。通信を確認するか --date で開催日を指定してください。")

    selected = set(days)
    periods = {latest} if not days else set()
    recordings = []
    for key, url in archives.items():
        if (days and key[0] not in {int(day[:4]) for day in days}) or (not days and key != latest):
            continue
        page = lib.fetch(url, "定例会の録画日程")
        for day, row in dated_rows(page.select_one(".gikai__col") if page else None, key[0]):
            if days and day not in days:
                continue
            selected.add(day)
            periods.add(key)
            for listing, kind in links(row, url):
                if query(listing, "tpl") == "gikai_result" and query(listing, "category_id") in {"3", "5"}:
                    items = lib.fetch(listing, "代表・一般質問の録画一覧")
                    recordings.extend(dict(row, period=key) for row in recording_rows(items, listing, day, kind, "archive"))

    quick = lib.fetch(QUICK + "/", "速報録画一覧")
    for heading in quick.select(".gikai__header") if quick else ():
        key = session_key(plain(heading))
        if (not days and key != latest) or (days and not year_for(plain(heading))):
            continue
        for day, row in dated_rows(heading.find_next_sibling("dl"), year_for(plain(heading))):
            if days and day not in days:
                continue
            for category in row.select(".gikaicate__col"):
                kind = plain(category.select_one("dt"))
                if "本会議" in kind:
                    selected.add(day)
                    if key:
                        periods.add(key)
                    recordings.extend(recording_rows(category, QUICK + "/", day, kind, "quick"))

    # The current question page may be available before the newest recording list.
    # Dates for a requested meeting can also be confirmed by official quick minutes.
    quick_minutes_link = f"{CITY}/02030/29172.html"
    quick_minutes = lib.fetch(quick_minutes_link, "速報会議録の一覧")
    pdf_days = set()
    for url, title in links(quick_minutes, quick_minutes_link):
        key = session_key(title)
        if not key or not urlsplit(url).path.lower().endswith(".pdf"):
            continue
        day = date_for(key[0], title)
        if not day or (days and day not in days) or (not days and key != latest):
            continue
        selected.add(day)
        periods.add(key)
        kind = "速報会議録（UDトーク）" if "UD" in title else "速報会議録"
        lib.fetch(url, kind, "pdf", title)
        if url in lib.sources:
            pdf_days.add(day)

    questions = []
    agenda_rows = {}
    for url, title in city_links.items():
        period = session_key(title)
        if period not in periods:
            continue
        if "質問項目" in title:
            doc = lib.fetch(url, "公式質問項目")
            if doc:
                for question in agenda(doc, url):
                    questions.append(question)
                    agenda_rows[question_key(period, question)] = question
        elif "審議結果" in title or title.endswith("の結果"):
            doc = lib.fetch(url, "定例会の審議結果")
            for child, label in links(doc, url):
                if label in {"代表質問", "一般質問", "質問と答弁の要旨"}:
                    lib.fetch(child, "質問と答弁の要旨")
        elif "開催します" in title or "放送予定表" in title:
            lib.fetch(url, "定例会の開催・放送案内")
    for row in recordings:
        if row["type"] == "archive" and row["topics"]:
            items = list(question_items(row["topics"].splitlines())) or [(row["topics"], "")]
            for question, parent in items:
                entry = dict(date=row["date"], kind=row["kind"], speaker=row["speaker"], question=question,
                             parent=parent, official_url=row["official_url"])
                matched = agenda_rows.get(question_key(row["period"], entry))
                if matched is None:
                    questions.append(entry)
                else:
                    matched.update(date=row["date"], recording_url=row["official_url"])

    index = lib.fetch(f"{VOICES}?ACT=100&KTYP=2,3&KGTP=1,2&SORT=0", "正式会議録の日程一覧")
    formal_days, speeches = set(), []
    for day, fino in dict(minutes_index(index)).items():
        if day in selected:
            base = f"{VOICES}?ACT=203&FINO={fino}&HATSUGENMODE=1&HYOUJIMODE=0"
            page = lib.fetch(base, "正式会議録", title=f"{day}の正式会議録")
            items = list(formal_speeches(page, day, fino, base)) if page else []
            if items:
                speeches.extend(items)
                formal_days.add(day)
            elif page:
                lib.errors.append(dict(kind="正式会議録", url=base, reason="発言アンカーが確認できません"))

    records = {row["id"]: row for row in recordings}
    for row in records.values():
        cache = cached_video(lib.root, row)
        if cache:
            row.update(cache)
    failures = []
    for rid in requested:
        matches = [row for row in records.values() if row["recording_id"] == rid]
        if len(matches) != 1:
            failures.append(dict(recording_id=rid, reason="対象日の公式録画一覧で録画IDを一意に特定できません"))
            continue
        row = matches[0]
        try:
            row.update(get_recording(lib, row))
        except (requests.RequestException, ValueError, OSError, KeyError) as exc:
            failures.append(dict(recording_id=rid, reason=str(exc)))
    return selected, questions, list(records.values()), speeches, formal_days, pdf_days, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, action="append", default=[], help="開催日。複数回指定できます")
    parser.add_argument("--video-id", action="append", default=[], help="元MP4も保存する公式録画ID")
    parser.add_argument("--out", type=Path, help="保存先フォルダ。既定は local/collection 以下")
    args = parser.parse_args()
    if any(not rid.isascii() or not rid.isdigit() for rid in args.video_id):
        parser.error("--video-id には公式録画の数字IDを指定してください")
    days = {day.isoformat() for day in args.date}
    root = args.out or ROOT / "local" / "collection" / ("_".join(sorted(days)) or "latest")
    lib = Library(root)
    try:
        selected, questions, recordings, speeches, formal, quick, failures = gather(
            lib, days, list(dict.fromkeys(args.video_id)))
    except (ValueError, OSError) as exc:
        write_json(root / "sources.json", dict(retrieved_at=lib.stamp, documents=list(lib.sources.values()), errors=lib.errors))
        parser.exit(1, f"{exc}\n")
    finally:
        lib.session.close()

    write_csv(root / "questions.csv", questions,
              ["date", "kind", "speaker", "question", "parent", "official_url", "recording_url"])
    write_csv(root / "recordings.csv", recordings, ["id", "recording_id", "date", "type", "kind", "speaker", "topics",
                                                  "official_url", "media_file", "media_sha256", "duration_s", "media_url"])
    write_csv(root / "speeches.csv", speeches, ["date", "fino", "huid", "speaker", "role", "text", "official_url"])
    summary = dict(retrieved_at=lib.stamp, dates=sorted(selected),
                   counts=dict(documents=len(lib.sources), questions=len(questions), recordings=len(recordings),
                               speeches=len(speeches), downloaded=sum(bool(row.get("media_file")) for row in recordings)),
                   formal_minutes=sorted(formal), quick_minutes=sorted(quick),
                   formal_minutes_not_found=sorted(selected-formal), errors=lib.errors, video_failures=failures)
    write_json(root / "sources.json", dict(**summary, documents=list(lib.sources.values())))
    write_json(root / "catalog.json", dict(observedAt=lib.stamp, videos=[], files=[
        dict(id=index, title=title, file=filename, group=group) for index, title, filename, group in (
            ("questions", "質問項目", "questions.csv", "収集台帳"),
            ("recordings", "公式録画一覧", "recordings.csv", "収集台帳"),
            ("speeches", "正式会議録・発言", "speeches.csv", "会議録"),
            ("sources", "出典・取得状況", "sources.json", "収集台帳"),
        )]))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"保存先 {root}")
    return 1 if failures or not (questions or recordings or speeches or quick) else 0


if __name__ == "__main__":
    sys.exit(main())
