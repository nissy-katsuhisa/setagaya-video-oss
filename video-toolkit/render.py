"""Assemble verified local segments as a vertical MP4."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile


def media_info(path):
    return json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,nb_frames",
        "-of", "json", str(path),
    ], text=True))


def assemble(cuts, output):
    if output.suffix.lower() != ".mp4":
        raise ValueError("出力ファイルには .mp4 を指定してください。")
    output = output.resolve()
    scenes = json.loads(cuts.read_text(encoding="utf-8-sig"))["scenes"]
    if not scenes:
        raise ValueError("scenes に素材区間を登録してください。")
    args, graph, pairs = [], [], []
    total_frames = 0
    for i, scene in enumerate(scenes):
        source = (cuts.parent / scene["source"]).resolve()
        if source == output:
            raise ValueError(f"出力先には元動画と異なるファイルを指定してください: {source.name}")
        start, end = (float(scene[key]) for key in ("start_s", "end_s"))
        info = media_info(source)
        types = {stream["codec_type"] for stream in info["streams"]}
        duration = float(info["format"]["duration"])
        if not all(map(math.isfinite, (start, end))) or not 0 <= start < end <= duration + .002:
            raise ValueError(f"区間が不正です: {source.name} ({start}–{end})")
        if "video" not in types:
            raise ValueError(f"映像ストリームがありません: {source.name}")
        frames = round((end - start) * 30)
        if not frames:
            raise ValueError(f"区間が1フレーム未満です: {source.name}")
        total_frames += frames
        args += ["-ss", str(start), "-t", str(end - start), "-i", str(source)]
        graph.append(
            f"[{i}:v:0]scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=white,setsar=1,fps=30,"
            f"tpad=stop=1:stop_mode=clone,trim=end_frame={frames},setpts=N/(30*TB),format=yuv420p[v{i}]"
        )
        audio = (f"[{i}:a:0]aresample=48000,aformat=channel_layouts=mono,apad"
                 if "audio" in types else "anullsrc=r=48000:cl=mono")
        graph.append(f"{audio},atrim=end_sample={frames * 1600},asetpts=N/SR/TB[a{i}]")
        pairs.append(f"[v{i}][a{i}]")
    graph.append("".join(pairs) + f"concat=n={len(scenes)}:v=1:a=1[v][a]")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as name:
        tmp = Path(name) / "video.mp4"
        subprocess.run([
            "ffmpeg", "-nostdin", "-v", "error", "-xerror", *args, "-filter_complex_threads", "2",
            "-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", "3",
            "-r", "30", "-fps_mode", "cfr",
            "-c:a", "aac", "-movflags", "+faststart", str(tmp),
        ], check=True)
        streams = media_info(tmp)["streams"]
        video = next((stream for stream in streams if stream["codec_type"] == "video"), {})
        if int(video.get("nb_frames", 0)) != total_frames:
            raise ValueError("出力フレーム数が指定区間と一致しません。切り抜き範囲と元映像を確認してください。")
        tmp.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cuts", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    assemble(args.cuts, args.output)
    print(args.output)
