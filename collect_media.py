"""Save an MP4 advertised by the council player and verify the transfer."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.parse import urlsplit

import requests

CDN = ".hotstreaming.info"
PLAYER_HOSTS = {"setagaya-city.stream.jfit.co.jp", "bn-setagaya-city.stream.jfit.co.jp"}
BLOCK_SIZE = 8 * 1024 * 1024
BYTE_RANGE = re.compile(r"bytes (\d+)-(\d+)/(\d+)")


def media_url(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    return (parts.scheme == "https" and not parts.username and not parts.password and
            (host.endswith(CDN) or host in PLAYER_HOSTS) and parts.path.lower().endswith(".mp4"))


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_body(response, out, expected=None):
    declared = response.headers.get("Content-Length")
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError("MP4のHTTPエンコードが想定外です")
    if declared and expected is not None and int(declared) != expected:
        raise ValueError("MP4のContent-Lengthが指定サイズと一致しません")
    length = 0
    for chunk in response.iter_content(1024 * 1024):
        length += len(chunk)
        if (expected is not None and length > expected) or (declared and length > int(declared)):
            raise ValueError("MP4の受信サイズが指定サイズを超えました")
        out.write(chunk)
    if not length or (expected is not None and length != expected) or (declared and length != int(declared)):
        raise ValueError("MP4の受信サイズが指定サイズと一致しません")
    return length


def range_body(response, out, first, last, total=None):
    match = BYTE_RANGE.fullmatch(response.headers.get("Content-Range", ""))
    if response.status_code != 206 or not match:
        raise ValueError("範囲取得のHTTP応答が不正です")
    start, end, size = map(int, match.groups())
    if (start, end) != (first, last) or not 0 <= first <= last < size or (total is not None and size != total):
        raise ValueError("Content-Rangeが指定範囲または合計サイズと一致しません")
    copy_body(response, out, last - first + 1)
    return size


def transfer(lib, url, referer, out):
    headers = {"Referer": referer, "Accept-Encoding": "identity"}
    try:
        first = lib.request(url, stream=True, headers={**headers, "Range": "bytes=0-0"}, allow_media=True)
    except requests.HTTPError as error:
        if error.response is None or error.response.status_code not in {400, 403, 416}:
            raise
        first = lib.request(url, stream=True, headers=headers, allow_media=True)

    with first:
        if first.status_code == 200:
            size = copy_body(first, out)
            return size, "HTTP 200", 1
        size = range_body(first, out, 0, 0)
    ranges = 1
    for offset in range(1, size, BLOCK_SIZE):
        last = min(offset + BLOCK_SIZE, size) - 1
        with lib.request(url, stream=True, headers={**headers, "Range": f"bytes={offset}-{last}"},
                         allow_media=True) as part:
            range_body(part, out, offset, last, size)
        ranges += 1
    if out.tell() != size:
        raise ValueError("結合したMP4の総サイズが一致しません")
    return size, "HTTP 206", ranges


def validate(path):
    try:
        info = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
            "-of", "json", str(path)
        ], text=True, stderr=subprocess.PIPE))
        duration = float(info["format"]["duration"])
        streams = {stream["codec_type"] for stream in info["streams"]}
        if duration <= 0 or not {"video", "audio"}.issubset(streams):
            raise ValueError("MP4に映像・音声または有効な尺がありません")
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "2",
            "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"
        ], check=True, stderr=subprocess.PIPE)
        return duration
    except FileNotFoundError as exc:
        raise ValueError("元MP4の保存にはFFmpegとffprobeをPATHに入れてください") from exc
    except (subprocess.CalledProcessError, KeyError) as exc:
        raise ValueError("取得したMP4の形式または全編のデコードを確認できません") from exc


def local_path(row):
    return Path("videos") / row["date"] / row["id"] / "original.mp4"


def cached_video(root, row):
    relative = local_path(row)
    target = root / relative
    index = target.with_name("media.json")
    if target.is_file() and index.is_file():
        try:
            previous = json.loads(index.read_text(encoding="utf-8"))
            if (previous.get("media_file") == relative.as_posix() and
                    media_url(previous.get("media_url", "")) and previous.get("bytes") == target.stat().st_size and
                    previous.get("media_sha256") == sha256(target)):
                return previous
        except (ValueError, OSError):
            pass
    return None


def save_video(lib, row, url):
    if row.get("media_url") == url:
        return {}  # The caller has already verified the cached file.
    relative = local_path(row)
    target = lib.root / relative
    index = target.with_name("media.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as name:
        temp = Path(name) / "original.mp4"
        with temp.open("wb") as output:
            size, transfer_method, requests_count = transfer(lib, url, row["official_url"], output)
        if temp.stat().st_size != size:
            raise ValueError("保存したMP4の総サイズが一致しません")
        media = dict(media_file=relative.as_posix(), media_url=url, media_sha256=sha256(temp),
                     duration_s=validate(temp), bytes=size, http_transfer=transfer_method,
                     http_requests=requests_count, verified_at=lib.stamp)
        staged_index = Path(name) / "media.json"
        staged_index.write_text(json.dumps(media, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(target)
        staged_index.replace(index)
        return media
