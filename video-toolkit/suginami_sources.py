"""Collect Suginami's public agendas and the corresponding council recordings."""
import argparse
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import Request, urlopen

from editorial import inspect_recording, official_url
from instagram_production import write_json

INDEX = "https://suginami.gijiroku.com/voices/g07_Video_Search.asp"
MINUTES = "https://suginami.gijiroku.com/voices/voices/g08v_viewh.asp"
QUESTION_FIELDS = ("date", "speaker", "question", "official_url", "recording_url", "parent", "topic_id")
RECORDING_FIELDS = ("id", "type", "date", "official_url", "media_file", "media_sha256", "duration_s")
SPEECH_FIELDS = ("date", "speaker", "role", "text", "official_url", "fino", "huid")
MEETING = re.compile(r"会議日\s*[:：]\s*令和\s*(\d+)年\s*(\d+)月\s*(\d+)日")
ITEM = re.compile(r"^\s*\d+\s*[.．]\s*(.+)")
STREAM_PROTOCOLS = "https,tls,tcp,httpproxy,crypto"


def page(url):
    from bs4 import BeautifulSoup

    with urlopen(Request(url, headers={"User-Agent": "Suginami council source reader"}), timeout=25) as response:
        return BeautifulSoup(response.read(2 * 1024 * 1024), "html.parser")


def official_links(soup, base, name, key):
    for anchor in soup.select("a[href]"):
        url = urljoin(base, anchor["href"])
        path = urlsplit(url)
        if (path.netloc == "suginami.gijiroku.com" and path.path.endswith("/" + name)
                and parse_qs(path.query).get(key)):
            yield official_url(url, "suginami")


def question_rows(soup, source):
    meeting = None
    questions = []
    for row in soup.find_all("tr"):
        cells = row.find_all("td", recursive=False)
        if not cells:
            continue
        if "kaigi_date" in cells[0].get("class", []):
            heading = MEETING.search(cells[0].get_text(" ", strip=True))
            meeting = None
            if heading:
                year, month, day = map(int, heading.groups())
                meeting = date(year + 2018, month, day).isoformat()
            continue
        if meeting is None or len(cells) < 4:
            continue
        category = cells[0].get_text(strip=True)
        if category not in {"一般質問", "代表質問"}:
            continue
        videos = list(official_links(cells[3], source, "g07_Video_View.asp", "SrchID"))
        if not videos:
            continue
        # A single agenda item from each speaker's recording keeps both videos on different topics.
        titles = [line.strip() for line in cells[2].stripped_strings if line.strip()]
        if not titles:
            continue
        match = ITEM.match(titles[0])
        title = match[1] if match else titles[0]
        speaker = re.split(r"[（(]", cells[1].get_text(" ", strip=True), maxsplit=1)[0].strip()
        if speaker and title:
            questions.append({"date": meeting, "speaker": speaker, "question": title,
                              "official_url": videos[0], "recording_url": videos[0], "parent": category})
    return questions


def topic_id(row):
    if row.get("topic_id"):
        return row["topic_id"]
    fields = [row[key] for key in ("date", "speaker", "question", "official_url")]
    return "Q" + hashlib.sha256(json.dumps(fields).encode()).hexdigest()[:12]


def read_csv(path):
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8-sig") as handle:
        return list(csv.DictReader(handle))


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        target = Path(tmp) / path.name
        with target.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fields)
            writer.writeheader()
            writer.writerows(rows)
        target.replace(path)


def discover(folder, queue):
    index = page(INDEX)
    meetings = list(dict.fromkeys(official_links(index, INDEX, "g07_Video_Search.asp", "NitteiID")))
    options = {}
    for link in meetings[:10]:
        for row in question_rows(page(link), link):
            options[row["recording_url"]] = row
    if not options:
        raise ValueError("杉並区議会の公式録画一覧から議題を取得できません")
    question_file = folder / "questions.csv"
    prior = {topic_id(row): row for row in read_csv(question_file)}
    prior_ids = {}
    for identifier, row in prior.items():
        prior_ids.setdefault(row["recording_url"], []).append(identifier)
    refreshed = {}
    for recording_url, row in options.items():
        # Preserve IDs in existing work orders when a recording's date is corrected.
        identifiers = prior_ids.get(recording_url) or [topic_id(row)]
        refreshed[identifiers[0]] = row
        for identifier in identifiers:
            prior[identifier] = row | {"topic_id": identifier}
    write_csv(question_file, QUESTION_FIELDS, prior.values())
    for name, fields in (("speeches.csv", SPEECH_FIELDS), ("recordings.csv", RECORDING_FIELDS)):
        dest = folder / name
        if not dest.exists():
            write_csv(dest, fields, [])
    if not (folder / "sources.json").exists():
        write_json(folder / "sources.json", {"documents": []})
    known = json.loads(queue.read_text(encoding="utf-8"))["topics"] if queue.is_file() else []
    seen = {item["topic_id"] for item in known}
    newest = sorted(refreshed.items(), key=lambda item: item[1]["date"], reverse=True)
    additions = [{"topic_id": identifier, "title": row["question"], "sources": [row["official_url"], MINUTES]}
                 for identifier, row in newest if identifier not in seen]
    write_json(queue, {"topics": known + additions})
    return {"discovered": len(options), "added": len(additions), "queue": len(known) + len(additions)}


def manifest_url(recording):
    soup = page(official_url(recording, "suginami"))
    for frame in soup.find_all("iframe", src=True):
        player = urlsplit(urljoin(recording, frame["src"]))
        if player.scheme != "https" or player.netloc != "www.videog.jp" or not player.path.startswith("/player/"):
            continue
        for js in page(player.geturl()).find_all("script"):
            for url in re.findall(r'"file"\s*:\s*"(https://[^"]+\.m3u8(?:\?[^"]*)?)"', js.get_text()):
                parsed = urlsplit(url)
                if re.fullmatch(r"[a-z0-9-]+\.videog\.jp", parsed.netloc):
                    return url
    raise ValueError("公式録画の公開プレーヤーから配信URLを確認できません")


def download(folder, identifier):
    row = next((row for row in read_csv(folder / "questions.csv") if topic_id(row) == identifier), None)
    if row is None:
        raise ValueError("収集した議題IDを指定してください")
    recording = row["recording_url"]
    shown = parse_qs(urlsplit(recording).query).get("SrchID", [""])[0]
    if not shown.isascii() or not shown.isdecimal():
        raise ValueError("録画ページのSrchIDを確認してください")
    key = "suginami-" + shown
    stored = folder / (key + ".mp4")
    records = {row["id"]: row for row in read_csv(folder / "recordings.csv")}
    existing = records.get(key)
    if existing and stored.is_file() and inspect_recording(stored)[0] == existing["media_sha256"]:
        if existing["date"] != row["date"]:
            existing["date"] = row["date"]
            write_csv(folder / "recordings.csv", RECORDING_FIELDS, records.values())
        return existing
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        target = Path(tmp) / "recording.mp4"
        stream = manifest_url(recording)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-rw_timeout", "30000000",
                        "-protocol_whitelist", STREAM_PROTOCOLS, "-i", stream,
                        "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", str(target)],
                       capture_output=True, check=True, timeout=900)
        digest, duration = inspect_recording(target)
        target.replace(stored)
    entry = {"id": key, "type": "archive", "date": row["date"], "official_url": recording, "media_file": stored.name,
             "media_sha256": digest, "duration_s": duration}
    records[key] = entry
    write_csv(folder / "recordings.csv", RECORDING_FIELDS, records.values())
    return entry


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", type=Path, default=Path("local"))
    commands = cli.add_subparsers(dest="action", required=True)
    commands.add_parser("discover")
    media = commands.add_parser("download")
    media.add_argument("topic_id")
    args = cli.parse_args()
    folder = args.local.resolve() / "collection" / "suginami"
    try:
        if args.action == "discover":
            output = discover(folder, args.local / "publishing" / "suginami-topics.json")
        else:
            output = download(folder, args.topic_id)
        print(json.dumps(output, ensure_ascii=False))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        cli.exit(1, f"杉並区議会の収集を続けられません。{error}\n")


if __name__ == "__main__":
    main()
