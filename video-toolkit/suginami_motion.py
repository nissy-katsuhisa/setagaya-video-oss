"""Locate sustained, local frame alternation in the text-free 30 fps V2 render."""
from collections import deque
from pathlib import Path
import subprocess

from PIL import Image, ImageChops


def alternating_intervals(frames):
    # At 144x256 each bin covers 16x16 thumbnail pixels. Look for A-B-A
    # luminance changes in the same bin across four successive triples.
    changes = [255 if value >= 20 else 0 for value in range(256)]
    similar = [255 if value <= 9 else 0 for value in range(256)]
    persistent = deque(maxlen=4)
    intervals = []
    first = second = previous_change = None
    for index, frame in enumerate(frames):
        change = ImageChops.difference(frame, second).point(changes) if second is not None else None
        if first is not None:
            returned = ImageChops.difference(frame, first).point(similar)
            alternating = ImageChops.darker(returned, ImageChops.darker(previous_change, change))
            tiles = alternating.resize((9, 16), Image.Resampling.BOX)
            persistent.append({i for i, value in enumerate(tiles.tobytes()) if value >= 25})
            if len(persistent) == 4 and set.intersection(*persistent):
                start = index - 5
                if intervals and start <= intervals[-1][1] + 1:
                    intervals[-1][1] = index
                else:
                    intervals.append([start, index])
        first, second, previous_change = second, frame, change
    return [[round(start / 30, 3), round(end / 30, 3)] for start, end in intervals]


def scan_flicker(silent: Path):
    size = (144, 256)
    count = size[0] * size[1]
    command = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(silent),
               "-an", "-vf", "scale=144:256:flags=area", "-pix_fmt", "gray", "-threads", "1",
               "-f", "rawvideo", "pipe:1"]
    with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
        def frames():
            while raw := process.stdout.read(count):
                if len(raw) != count:
                    raise ValueError("ちらつき検査用フレームが欠けています")
                yield Image.frombytes("L", size, raw)
        try:
            intervals = alternating_intervals(frames())
        finally:
            process.stdout.close()
        if process.wait():
            raise ValueError("V2の無音映像をちらつき検査用にデコードできませんでした")
    return intervals
