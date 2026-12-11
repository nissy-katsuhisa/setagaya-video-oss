"""Fit a final Reel into the upload size verified on the publishing environment."""
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path


# A 5,919,173-byte full upload reached FINISHED on the Meta upload host.
MAX_UPLOAD_BYTES = 5_800_000


def fit_upload_size(path):
    if path.stat().st_size <= MAX_UPLOAD_BYTES:
        return
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,bit_rate",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    info = json.loads(probe.stdout)
    duration = float(info["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("投稿用動画の長さを確認できません")
    audio_rate = sum(int(stream["bit_rate"]) if stream.get("bit_rate", "").isdigit() else 160_000
                     for stream in info["streams"] if stream["codec_type"] == "audio")
    # Leave room for MP4 overhead and rate-control variation while copying the audio.
    video_rate = int(MAX_UPLOAD_BYTES * 0.96 * 8 / duration) - audio_rate
    if video_rate <= 0:
        raise ValueError("投稿用動画が確認済みの容量に収まりません")
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        work = Path(directory)
        output = work / path.name
        common = [
            "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(path), "-map", "0:v:0",
            "-c:v", "libx264", "-preset", "medium", "-threads", "3", "-b:v", str(video_rate),
            "-passlogfile", str(work / "encode"),
        ]
        subprocess.run(common + ["-pass", "1", "-an", "-f", "null", os.devnull], check=True)
        subprocess.run(common + ["-pass", "2", "-map", "0:a:0?", "-c:a", "copy",
                                "-movflags", "+faststart", str(output)], check=True)
        if output.stat().st_size > MAX_UPLOAD_BYTES:
            raise ValueError("投稿用動画が確認済みの容量に収まりません")
        output.replace(path)
