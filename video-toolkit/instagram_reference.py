"""Measure reference Reels and pass verified structure to V2 production."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from instagram_d1 import reel_url


ROLES = frozenset(("hook", "answer", "context", "evidence", "example", "caveat", "close"))
CUT = re.compile(r"\bpts_time:([0-9.]+)")


def seconds(value, *, positive=False):
    return type(value) in (int, float) and 0 <= value < float("inf") and (value > 0 or not positive)


def note(value):
    return isinstance(value, str) and bool(value.strip())


def measure(video):
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=duration:format=duration", "-of", "json", str(video)],
        check=True, capture_output=True, text=True,
    )
    track = json.loads(probe.stdout)
    if not track["streams"]:
        raise ValueError("参考ファイルに映像がありません")
    duration = round(float(track["streams"][0].get("duration") or track["format"]["duration"]), 3)
    if not seconds(duration, positive=True):
        raise ValueError("参考動画の尺を確認できません")
    scenes = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostdin", "-i", str(video), "-filter_threads", "1",
         "-vf", "scale=320:-2,select='gt(scene,0.3)',showinfo", "-an", "-f", "null", "-"],
        check=True, capture_output=True, text=True,
    )
    times = {round(float(match), 3) for match in CUT.findall(scenes.stderr)}
    return {"duration_s": duration, "visual_changes_s": sorted(time for time in times if 0 < time < duration)}


def confirmed_structure(value):
    if not isinstance(value, dict) or not reel_url(value.get("url")):
        raise ValueError("構成を確認した参考リールのURLが必要です")
    timeline = value.get("structure", {})
    duration, beats = timeline.get("duration_s"), timeline.get("beats")
    if not seconds(duration, positive=True) or not isinstance(beats, list) or not beats:
        raise ValueError("参考リールの尺と全編の構成を確認してください")
    end = 0
    for beat in beats:
        start, next_end = beat.get("start_s"), beat.get("end_s")
        if (not seconds(start) or not seconds(next_end) or start != end
                or not start < next_end <= duration or beat.get("role") not in ROLES
                or not note(beat.get("summary"))):
            raise ValueError("参考リールの構成は0秒から順に、区間と役割を連続して記録してください")
        end = next_end
    if end != duration or beats[0]["role"] != "hook":
        raise ValueError("参考動画の冒頭から終了までの構成を記録してください")
    answer = next((beat["start_s"] for beat in beats if beat["role"] == "answer"), None)
    cuts = timeline.get("visual_changes_s", [])
    if (not isinstance(cuts, list) or any(not seconds(time, positive=True) or time >= duration for time in cuts)
            or cuts != sorted(set(cuts))):
        raise ValueError("画面変化の計測時刻を昇順で記録してください")
    return {"url": value["url"], "duration_s": duration, "first_answer_s": answer,
            "visual_changes_s": cuts, "beats": beats}


def production_story(value, references):
    if not isinstance(value, dict) or value.get("reference_url") not in {item["url"] for item in references}:
        raise ValueError("台本の構成に使った確認済み参考リールを指定してください")
    target, beats = value.get("target_s"), value.get("beats")
    if not seconds(target, positive=True) or not note(value.get("rationale")) or not isinstance(beats, list):
        raise ValueError("構成に合わせた目標尺と、尺を選んだ理由を記録してください")
    for beat in beats:
        if not seconds(beat.get("seconds"), positive=True) or beat.get("role") not in ROLES or not note(beat.get("summary")):
            raise ValueError("構成の各場面に役割、尺、内容を記録してください")
    roles = {beat["role"] for beat in beats}
    if (not {"hook", "answer", "evidence"}.issubset(roles) or beats[0]["role"] != "hook"
            or abs(sum(beat["seconds"] for beat in beats) - target) > 0.1):
        raise ValueError("冒頭、答え、根拠を含め、場面の予定秒数を目標尺と揃えてください")
    return value


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("measure").add_argument("video", type=Path)
    commands.add_parser("check").add_argument("analysis", type=Path)
    args = cli.parse_args()
    try:
        result = measure(args.video.resolve()) if args.command == "measure" else confirmed_structure(
            json.loads(args.analysis.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        cli.exit(1, f"参考リールの構成を確認できません。{error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
