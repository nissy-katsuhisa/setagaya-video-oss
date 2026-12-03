"""Build the dashboard from a local, relative-path catalog."""
import argparse
import csv
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

BASE = Path(__file__).resolve().parent
EXAMPLES = BASE.parent / "video-toolkit" / "examples"


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise ValueError("id は小文字の英数字とハイフンで指定してください。")
    return value


def build(config_file, output=BASE / "dist"):
    config = json.loads(config_file.read_text(encoding="utf-8-sig"))
    project = config_file.resolve().parent

    def material(relative):
        path = (project / relative).resolve(strict=True)
        if not path.is_relative_to(project) or not path.is_file():
            raise ValueError(f"カタログと同じフォルダ内のファイルを指定してください: {relative}")
        return path

    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as name:
        site = Path(name) / "dist"
        shutil.copytree(BASE / "web", site)
        (site / "data").mkdir()
        (site / "media").mkdir()
        videos, files = [], []
        file_ids, video_ids = set(), set()
        for item in config.get("files", []):
            key = identifier(item["id"])
            if key in file_ids:
                raise ValueError(f"重複した資料ID: {key}")
            file_ids.add(key)
            source = material(item["file"])
            suffix = source.suffix.lower()
            if suffix not in {".csv", ".md", ".json", ".txt"}:
                raise ValueError(f"未対応の資料形式: {source.name}")
            target = f"data/{key}{suffix}"
            shutil.copyfile(source, site / target)
            entry = dict(id=key, title=item["title"], group=item["group"], format=suffix[1:].upper(),
                         detail=item.get("detail", ""), url=target)
            if suffix == ".csv":
                with source.open(encoding="utf-8-sig", newline="") as stream:
                    reader = csv.DictReader(stream)
                    columns = item.get("columns") or {field: field for field in reader.fieldnames or []}
                    rows = [{field: row.get(field) or "" for field in columns} for row in reader]
                entry.update(columns=columns, rows=rows, count=len(rows))
            else:
                entry["text"] = source.read_text(encoding="utf-8-sig")
            files.append(entry)

        for item in config.get("videos", []):
            key = identifier(item["id"])
            if key in video_ids:
                raise ValueError(f"重複した動画ID: {key}")
            video_ids.add(key)
            source = material(item["video"])
            if source.suffix.lower() != ".mp4":
                raise ValueError(f"動画はMP4で指定してください: {source.name}")
            duration = float(subprocess.check_output([
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(source),
            ], text=True))
            video_path = f"media/{key}.mp4"
            poster = f"media/{key}.jpg"
            shutil.copyfile(source, site / video_path)
            if "poster" in item:
                if material(item["poster"]).suffix.lower() not in {".jpg", ".jpeg"}:
                    raise ValueError("ポスターはJPEGで指定してください。")
                shutil.copyfile(material(item["poster"]), site / poster)
            else:
                seek = max(0.0, min(float(item.get("poster_at_s", 0)), duration - .1))
                subprocess.run([
                    "ffmpeg", "-nostdin", "-v", "error", "-ss", str(seek), "-i", str(source), "-frames:v", "1",
                    "-vf", "scale=600:720:force_original_aspect_ratio=decrease,pad=600:720:(ow-iw)/2:(oh-ih)/2:#e9f2ee",
                    "-threads", "1", str(site / poster),
                ], check=True)
            entry = {k: item.get(k, "") for k in ("title", "question", "category", "date", "speaker", "board")}
            entry.update(issue=item.get("issue", ""), persona=item.get("persona", ""), outline=item.get("outline", []))
            videos.append(dict(entry, id=key, url=video_path, poster=poster, duration=duration))

        payload = dict(videos=videos, files=files, observedAt=config.get("observedAt"), demo=config.get("demo", False))
        (site / "catalog.js").write_text("window.councilCatalog=" + json.dumps(payload, ensure_ascii=False) + ";\n", encoding="utf-8")
        if output.exists():
            shutil.rmtree(output)
        site.rename(output)
    print(output)


def main(default_output=BASE / "dist"):
    parser = argparse.ArgumentParser()
    parser.add_argument("config", nargs="?", type=Path, default=EXAMPLES / "catalog.json")
    args = parser.parse_args()
    build(args.config, default_output)


if __name__ == "__main__":
    main()
