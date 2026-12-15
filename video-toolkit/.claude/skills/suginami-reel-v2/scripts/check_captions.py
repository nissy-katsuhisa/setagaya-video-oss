"""Check visible ASS text against the Suginami Reel V2 safe area using libass."""

import argparse
from collections import deque
from fractions import Fraction
import json
from pathlib import Path
import re
import subprocess


SAFE_LEFT, SAFE_TOP, SAFE_RIGHT, SAFE_BOTTOM = 156, 280, 856, 1456
BOX = re.compile(r"x1:(\d+) x2:(\d+) y1:(\d+) y2:(\d+)")
TIME = re.compile(r"pts_time:(\S+)")


def check(folder):
    for name in ("final.mp4", "captions.ass"):
        if not (folder / name).is_file():
            raise ValueError(f"{name} がありません")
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
    except (OSError, ValueError, ZeroDivisionError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
