"""Assemble a complete vertical explainer from a production plan and verified cuts."""
import argparse
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from render import assemble, media_info
from instagram_treatment import valid_caption_style
from video_art import ICONS, SIZE, frame
from suginami_minutes import MODE

ROOT = Path(__file__).resolve().parent
OPENING = ROOT / ".claude/skills/council-video-design/references/setagaya-opening/setagaya-opening-base.mp4"
EXAMPLES = ROOT / "examples"
FPS = 30
RATE = 48000
SAMPLES_PER_FRAME = RATE // FPS
FFMPEG = ["ffmpeg", "-nostdin", "-v", "error", "-xerror"]
AV_CODEC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "3", "-pix_fmt", "yuv420p"]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def resolve(directory, name):
    return (directory / name).resolve(strict=True)


def pick_font(explicit, demo):
    supplied = explicit or os.environ.get("VIDEO_FONT")
    if supplied:
        return Path(supplied).resolve(strict=True)
    if demo:
        return EXAMPLES / "sample-font.otf"
    candidates = [
        "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
        "/System/Library/Fonts/Hiragino Sans W3.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "C:/Windows/Fonts/YuGothM.ttc",
    ]
    for candidate in map(Path, candidates):
        if candidate.is_file():
            return candidate
    raise ValueError("日本語フォントを --font または VIDEO_FONT で指定してください")


@lru_cache(maxsize=16)
def recording_digest(path, size, mtime_ns):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_audio(path):
    info = media_info(path)
    if not any(track["codec_type"] == "audio" for track in info["streams"]):
        raise ValueError(f"音声トラックがありません（{path.name}）")
    duration = float(info["format"]["duration"])
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(f"音声の尺が無効です（{path.name}）")
    return duration


def check_subtitles(scene, duration):
    subtitles = scene.get("subtitles")
    if subtitles is None:
        text = scene.get("narration_text", "").strip()
        subtitles = [{"text": text, "start_s": 0, "end_s": duration}] if text else []
    previous_end = 0
    for row in subtitles:
        start, end = (float(row[key]) for key in ("start_s", "end_s"))
        if not (0 <= previous_end <= start < end <= duration + .002 and row["text"].strip()):
            raise ValueError(f"字幕の時刻や内容が無効です（{scene['kind']}）")
        row.update(start_s=start, end_s=end)
        previous_end = end
    if scene.get("subtitle_position", "bottom") not in {"top", "bottom"}:
        raise ValueError("subtitle_position は top または bottom を指定してください")
    scene["subtitles"] = subtitles


def load_plan(path, output):
    plan = read_json(path)
    if not plan["title"].strip():
        raise ValueError("動画のタイトルを指定してください")
    minutes_mode = plan.get("source_mode") == MODE
    if not minutes_mode:
        cut_file = resolve(path.parent, plan["cuts"])
        cuts = read_json(cut_file)
        if cuts.get("status") != "verified_clips":
            raise ValueError("質問と答弁を録画と照合し、editorial.py finish で cuts.json を更新してください")
        clips = {clip["id"]: clip for clip in cuts["scenes"]}
        if len(clips) != len(cuts["scenes"]):
            raise ValueError("cuts.json の区間IDが重複しています")
    scenes = plan["scenes"]
    opening = None if minutes_mode else (
        resolve(path.parent, plan["opening_video"]) if plan.get("opening_video") else OPENING
    )
    style = plan.get("caption_style", {})
    if not isinstance(style, dict) or any(not valid_caption_style(key, value) for key, value in style.items()):
        raise ValueError("caption_style の設定を確認してください")
    kinds = [scene["kind"] for scene in scenes]
    if (kinds[:2] != ["hook", "question"] or kinds[-1] != "answer"
            or "explanation" not in kinds
            or any(kind not in {"explanation", "answer"} for kind in kinds[2:])):
        raise ValueError("冒頭、質問、解説、答弁の順に構成してください")

    for scene in scenes:
        kind = scene["kind"]
        if not minutes_mode and kind in {"question", "answer"}:
            clip = clips[scene["clip_id"]].copy()
            if clip["role"] != kind:
                raise ValueError(f"場面と原音区間の役割が一致しません（{clip['id']}）")
            source = resolve(cut_file.parent, clip["source"])
            full_duration = check_audio(source)
            start, end = (float(clip[key]) for key in ("start_s", "end_s"))
            if not 0 <= start < end <= full_duration + .002:
                raise ValueError(f"元録画の区間が無効です（{clip['id']}）")
            if clip.get("media_sha256"):
                stat = source.stat()
                if recording_digest(source, stat.st_size, stat.st_mtime_ns) != clip["media_sha256"]:
                    raise ValueError(f"照合時の録画とSHA-256が一致しません（{source.name}）")
            clip["source"] = str(source)
            scene["clip"] = clip
            scene["frames"] = round((end - start) * FPS)
        else:
            if not scene.get("narration"):
                raise ValueError(f"{kind} に録音済みの narration ファイルを指定してください")
            source = resolve(path.parent, scene["narration"])
            scene["audio_path"] = source
            frames = math.ceil(check_audio(source) * FPS)
            scene["frames"] = max(5 * FPS, frames) if kind == "hook" else frames
            if kind == "hook":
                scene["title"] = scene.get("title") or plan["title"]
                if opening:
                    scene["opening_video"] = opening
                scene["council_label"] = plan.get("council_label", "世田谷区議会")
                if scene.get("motif", "building") not in ICONS:
                    raise ValueError("冒頭の motif を確認してください")
            else:
                if not scene.get("title", "").strip() or not 1 <= len(scene.get("diagram", [])) <= 3:
                    raise ValueError("解説にはタイトルと1〜3個の diagram 項目を指定してください")
                if any(node["icon"] not in ICONS or not node["label"].strip() for node in scene["diagram"]):
                    raise ValueError("図解のラベルと icon を確認してください")
        if source == output or output == opening or output == OPENING:
            raise ValueError("出力には別のファイル名を指定してください")
        if scene["frames"] < 2:
            raise ValueError("場面が短すぎます")
        check_subtitles(scene, scene["frames"] / FPS)
        prefix = "hook_caption_" if kind == "hook" else "body_caption_"
        scene["subtitle_size"] = round(26 * style.get(prefix + "scale", 100) / 100)
        if kind == "hook":
            scene["subtitle_color"] = "white"
        for setting in ("color", "position"):
            if prefix + setting in style:
                scene["subtitle_" + setting] = style[prefix + setting]
    if any(key.startswith("hook_caption_") for key in style) and not any(
            row["start_s"] < 3 for row in scenes[0]["subtitles"]):
        raise ValueError("冒頭3秒以内に冒頭字幕を指定してください")
    if any(key.startswith("body_caption_") for key in style) and not any(scene["subtitles"] for scene in scenes[1:]):
        raise ValueError("本文字幕の変更には本文中の字幕が必要です")
    return plan


def encode_scene(scene, index, folder, font):
    kind, count = scene["kind"], scene["frames"]
    duration = count / FPS
    opening = scene.get("opening_video") if kind == "hook" else None
    background = opening
    if "clip" in scene:
        clip_file = folder / f"cut-{index}.json"
        clip_file.write_text(json.dumps({"scenes": [scene["clip"]]}), encoding="utf-8")
        background = folder / f"clip-{index}.mp4"
        assemble(clip_file, background)
        audio_input = background
    else:
        audio_input = scene["audio_path"]
    args = FFMPEG + ["-i", str(audio_input)]
    if opening:
        args += ["-i", str(opening)]
    art_index = 2 if opening else 1
    args += ["-f", "rawvideo", "-pixel_format", "rgba", "-video_size", f"{SIZE[0]}x{SIZE[1]}",
             "-framerate", str(FPS), "-i", "pipe:0", "-filter_complex_threads", "2"]

    layers = f"[{art_index}:v]scale=1080:1920:flags=lanczos,setsar=1"
    if background:
        index_bg = 1 if opening else 0
        sizing = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1," if opening else ""
        graph = (
            f"[{index_bg}:v]{sizing}fps=30,tpad=stop_mode=clone:stop_duration={duration:.6f}[background];"
            f"{layers}[art];[background][art]overlay=shortest=1"
        )
    else:
        graph = layers
    ripple = min(.012, duration / 4)
    graph += f",trim=end_frame={count},setpts=N/(30*TB)[v];"
    graph += (
        f"[0:a]aresample={RATE},aformat=channel_layouts=mono,apad,atrim=end_sample={count*SAMPLES_PER_FRAME},"
        f"asetpts=N/SR/TB,afade=t=in:d={ripple},afade=t=out:st={duration-ripple:.6f}:d={ripple}[a]"
    )
    target = folder / f"part-{index}.mkv"
    args += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", *AV_CODEC,
             "-c:a", "pcm_s16le", str(target)]
    with subprocess.Popen(args, stdin=subprocess.PIPE) as encoder:
        try:
            for number in range(count):
                encoder.stdin.write(frame(scene, number / FPS, duration, font).tobytes())
        finally:
            encoder.stdin.close()
        if encoder.wait():
            raise ValueError(f"場面 {index + 1} の書き出しに失敗しました")
    return target


def join(pieces, scenes, target, *, comment=None):
    args, graph = FFMPEG.copy(), []
    for i, (piece, scene) in enumerate(zip(pieces, scenes)):
        args.extend(("-i", str(piece)))
        graph.extend((
            f"[{i}:v]trim=end_frame={scene['frames']},setpts=N/(30*TB)[v{i}]",
            f"[{i}:a]atrim=end_sample={scene['frames']*SAMPLES_PER_FRAME},asetpts=N/SR/TB[a{i}]",
        ))
    pairs = "".join(f"[v{i}][a{i}]" for i in range(len(scenes)))
    graph.append(f"{pairs}concat=n={len(scenes)}:v=1:a=1[v][a]")
    subprocess.run([
        *args, "-filter_complex_threads", "2", "-filter_complex", ";".join(graph),
        "-map", "[v]", "-map", "[a]", *AV_CODEC, "-r", str(FPS), "-fps_mode", "cfr",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        "-metadata", "comment=" + (comment or "Map data © OpenStreetMap contributors, https://www.openstreetmap.org/copyright"),
        str(target),
    ], check=True)


def make_video(plan_file, output, font_path=None):
    output = output.resolve()
    if output.suffix.lower() != ".mp4":
        raise ValueError("出力に .mp4 を指定してください")
    plan = load_plan(plan_file.resolve(), output)
    font = pick_font(font_path, plan.get("demo", False))
    scenes = plan["scenes"]
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as name:
        folder = Path(name)
        pieces = [encode_scene(scene, i, folder, font) for i, scene in enumerate(scenes)]
        target = folder / "video.mp4"
        treatment = plan.get("instagram_experiment")
        comment = None
        if treatment:
            comment = json.dumps({key: treatment[key] for key in ("experiment_id", "plan_id", "change")},
                                 ensure_ascii=False, separators=(",", ":"))
            if plan.get("music_and_map_credits"):
                comment += "\n" + plan["music_and_map_credits"]
        join(pieces, scenes, target, comment=comment)
        info = media_info(target)
        video = next(track for track in info["streams"] if track["codec_type"] == "video")
        expected = sum(scene["frames"] for scene in scenes)
        if int(video.get("nb_frames", 0)) != expected:
            raise ValueError("書き出しのフレーム数が場面の合計と一致しません")
        target.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="video-plan.json")
    parser.add_argument("output", type=Path)
    parser.add_argument("--font", type=Path, help="日本語書体のファイル")
    args = parser.parse_args()
    try:
        make_video(args.plan, args.output, args.font)
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f"動画を書き出せませんでした。{error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
