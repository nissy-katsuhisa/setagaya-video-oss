"""Check visible ASS text against the Suginami Reel V2 safe area using libass."""

import argparse
from collections import deque
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess
import unicodedata


SAFE_LEFT, SAFE_TOP, SAFE_RIGHT, SAFE_BOTTOM = 156, 280, 856, 1456
BOX = re.compile(r"x1:(\d+) x2:(\d+) y1:(\d+) y2:(\d+)")
TIME = re.compile(r"pts_time:(\S+)")


MIN_TEXT_SIZE = 86
KANA = r"[ァ-ヺー]"
KANA_END = re.compile(KANA + r"$")
LINE_START = re.compile(r"^[、。,.?!:;・ーっゃゅょぁぃぅぇぉァィゥェォャュョッ)」』】\]]")
LINE_END = re.compile(r"[(「『【\[]$")


def check_ass_layout(path):
    """Check authored lines before libass measures the final glyph bounds."""
    section = ""
    columns = []
    script = {}
    styles = {}
    events = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line.startswith("["):
            section, columns = line.lower(), []
            continue
        key, sep, value = line.partition(":")
        if not sep or line.startswith(";"):
            continue
        key = key.lower()
        if section == "[script info]":
            script[key] = value.strip()
        elif key == "format":
            columns = [field.strip().lower() for field in value.split(",")]
        elif (section, key) in {("[v4+ styles]", "style"), ("[events]", "dialogue")}:
            fields = value.strip().split(",", len(columns) - 1)
            if not columns or len(fields) != len(columns):
                raise ValueError("ASSのFormatとスタイル・字幕の列を照合してください")
            row = dict(zip(columns, fields))
            if key == "style":
                styles[row["name"].strip()] = row
            else:
                events.append(row)
    if (script.get("playresx"), script.get("playresy"), script.get("wrapstyle")) != ("1080", "1920", "2"):
        raise ValueError("ASSは1080×1920、WrapStyle: 2で作り、意味の切れ目に手動改行してください")
    for row in events:
        check_dialogue_layout(styles, row)


def check_dialogue_layout(styles, row):
    start, text = row["start"].strip(), row["text"]
    plain = unicodedata.normalize("NFKC", re.sub(r"\{[^}]*\}", "", text))
    lines = [line.strip() for line in re.split(r"\\[Nn]", plain)]
    for left, right in zip(lines, lines[1:]):
        if (KANA_END.search(left) and re.match(KANA, right)) or LINE_END.search(left) or LINE_START.match(right):
            raise ValueError(f"{start} 字幕が単語・約物の途中で改行されています。文節で分けてください")
    if re.search(r"\\q[013]", text):
        raise ValueError(f"{start} ASSの自動折り返しを解除してください")
    style = styles[row["style"].strip()]
    size, sx, sy = (float(style[k]) for k in ("fontsize", "scalex", "scaley"))
    for part in re.split(r"(\{[^}]*\})", text):
        if part.startswith("{"):
            for tag in re.finditer(r"\\(r([^\\}()]*)|fs([+-]?[\d.]+)|fsc([xy])([\d.]+))", part):
                if tag[2] is not None:
                    style = styles[(tag[2] or row["style"]).strip()]
                    size, sx, sy = (float(style[k]) for k in ("fontsize", "scalex", "scaley"))
                elif tag[3] is not None:
                    size = size + float(tag[3]) if tag[3][0] in "+-" else float(tag[3])
                elif tag[4] == "x":
                    sx = float(tag[5])
                else:
                    sy = float(tag[5])
        elif re.sub(r"\\[Nnh]", "", part).strip() and size * min(sx, sy) / 100 < MIN_TEXT_SIZE:
            raise ValueError(f"{start} 字幕の文字が小さすぎます。横1080換算で{MIN_TEXT_SIZE}以上にしてください")


def check(folder):
    for name in ("final.mp4", "captions.ass"):
        if not (folder / name).is_file():
            raise ValueError(f"{name} がありません")
    check_ass_layout(folder / "captions.ass")
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,avg_frame_rate", "-of", "json", "final.mp4"],
        cwd=folder, check=True, capture_output=True, text=True,
    )
    streams = json.loads(probe.stdout)["streams"]
    video = next((stream for stream in streams if stream["codec_type"] == "video"), {})
    if (video.get("width"), video.get("height")) != (1080, 1920):
        raise ValueError("映像のサイズを1080×1920にしてください")
    if Fraction(video["avg_frame_rate"]) != 30:
        raise ValueError("映像のフレームレートを30fpsにしてください")
    if not any(stream["codec_type"] == "audio" for stream in streams):
        raise ValueError("完成MP4に音声ストリームがありません")

    # Preserve the video frame times. The alpha plane contains only the ASS
    # overlay, including dark outlines and shadows that a luma mask would miss.
    filters = ("setpts=PTS-STARTPTS,format=rgba,colorchannelmixer=aa=0,"
               "ass=captions.ass:fontsdir=fonts:alpha=1,alphaextract,bbox=min_val=1")
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-xerror",
               "-filter_threads", "1", "-i", "final.mp4", "-map", "0:v:0",
               "-vf", filters, "-an", "-f", "null", "-"]
    visible_frames = 0
    outside_frames = 0
    examples = []
    recent_log = deque(maxlen=8)
    with subprocess.Popen(command, cwd=folder, stderr=subprocess.PIPE,
                          text=True, errors="replace") as process:
        for line in process.stderr:
            if "[Parsed_bbox_" not in line:
                recent_log.append(line.strip())
                continue
            box = BOX.search(line)
            if box is None:
                continue
            visible_frames += 1
            left, right, top, bottom = map(int, box.groups())
            if left < SAFE_LEFT or right > SAFE_RIGHT or top < SAFE_TOP or bottom > SAFE_BOTTOM:
                outside_frames += 1
                if len(examples) < 4:
                    time = TIME.search(line).group(1)
                    examples.append(f"{time}秒 x={left}〜{right} y={top}〜{bottom}")
        if process.wait():
            raise ValueError("FFmpegで字幕を検査できませんでした\n" + "\n".join(recent_log))
    if not visible_frames:
        raise ValueError("動画の再生時間内に可視のASS字幕がありません")
    if outside_frames:
        raise ValueError(f"字幕が安全枠を越えたフレームは{outside_frames}件\n" + "\n".join(examples))
    print(f"字幕を表示した{visible_frames}フレームはすべて安全枠内です")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="final.mp4 と captions.ass のある制作物フォルダ")
    args = parser.parse_args()
    try:
        check(args.folder)
    except (KeyError, OSError, ValueError, ZeroDivisionError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
