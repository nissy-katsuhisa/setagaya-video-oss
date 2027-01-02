"""Prepare private listening copies. This does not score, upload or approve a video."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import wave


def prepare(request, output):
    if request.is_symlink() or not request.is_file():
        raise ValueError("Invalid request")
    artifact = json.loads(request.read_text(encoding="utf8"))["artifact"]
    source = request.parent / "final.mp4"
    if artifact["video"] != source.name or source.is_symlink() or not source.is_file():
        raise ValueError("Unexpected video path")
    with source.open("rb") as video:
        if hashlib.file_digest(video, "sha256").hexdigest() != artifact["video_sha256"]:
            raise ValueError("Video hash mismatch")
        video.seek(0)
        parents = output.resolve().parents
        if (output.exists() or output.is_symlink() or request.parent.resolve() in parents
                or any((parent / ".git").is_file() or (parent / ".git" / "HEAD").exists()
                       or (parent / ".instagram-cloud.json").exists()
                       or parent.name == "local" for parent in parents)):
            raise ValueError("Use a new private directory outside the package")
        with tempfile.TemporaryDirectory(dir=output.parent) as temp:
            root = Path(temp)
            # Read a seekable verified descriptor, even for MP4s with the index at EOF.
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                            "-protocol_whitelist", "file", "-f", "mov", "-i",
                            f"/proc/self/fd/{video.fileno()}", "-map", "0:a:0", "-vn", "-ar", "16000",
                            "-ac", "1", "-c:a", "pcm_s16le", str(root / "full.wav")],
                           pass_fds=(video.fileno(),), check=True, timeout=120, stderr=subprocess.DEVNULL)
            video.seek(0)
            if hashlib.file_digest(video, "sha256").hexdigest() != artifact["video_sha256"]:
                raise ValueError("Video changed during decoding")
            with wave.open(str(root / "full.wav")) as audio:
                total = audio.getnframes()
                if not total:
                    raise ValueError("No audio")
                clips = []
                for start in range(0, total, 80000):
                    stop = min(total, start + 88000)
                    with wave.open(str(root / f"{len(clips):03d}.wav"), "wb") as out:
                        out.setparams(audio.getparams())
                        audio.setpos(start)
                        out.writeframes(audio.readframes(stop - start))
                    clips.append([start / 16000, stop / 16000])
                    if stop == total:
                        break
            (root / "clips.json").write_text(json.dumps({"video_sha256": artifact["video_sha256"],
                                                         "intervals": clips, "status": "listen_required"}))
            root.rename(output)
            return len(clips)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("request", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        clips = prepare(args.request, args.output)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, wave.Error, EOFError):
        parser.exit(1, "audio_unverified: no review decision\n")
    print("listen_required", clips)
