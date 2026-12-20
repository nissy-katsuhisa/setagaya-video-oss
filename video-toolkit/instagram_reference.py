"""Measure reference Reels and pass verified structure to V2 production."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import parse_qs, urlsplit, urlunsplit

from instagram_d1 import reel_url


ROLES = frozenset(("hook", "answer", "context", "evidence", "example", "caveat", "close"))
CUT = re.compile(r"\bpts_time:([0-9.]+)")
FILE_REFERENCE = re.compile(r"reference://attachment/([a-f0-9]{64})\Z")
PERFORMANCE_EVIDENCE = frozenset(("public_metrics", "retention", "viewer_comments", "comparison"))


def seconds(value, *, positive=False):
    return type(value) in (int, float) and 0 <= value < float("inf") and (value > 0 or not positive)


def note(value):
    return isinstance(value, str) and bool(value.strip())


def canonical_reference(value):
    if not note(value):
        raise ValueError("参考動画の公開URLを指定するか動画ファイルを添付してください")
    value = value.strip()
    if FILE_REFERENCE.fullmatch(value):
        return value
    parts = urlsplit(value)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.password is not None
            or not parts.path or parts.path == "/" or any(char.isspace() for char in value)):
        raise ValueError("認証情報の入っていない参考動画の公開HTTPS URLを指定してください")
    if reel_url(value):
        return f"https://www.instagram.com{parts.path.rstrip('/')}/"
    if parts.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}:
        if parts.hostname == "youtu.be":
            video_id = parts.path.strip("/")
        elif parts.path.startswith("/shorts/"):
            video_id = parts.path.removeprefix("/shorts/").strip("/")
        else:
            video_id = parse_qs(parts.query).get("v", [""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            raise ValueError("YouTubeの動画またはShortsのURLを指定してください")
        return f"https://www.youtube.com/watch?v={video_id}"
    return urlunsplit(("https", parts.netloc.lower(), parts.path, "", ""))


def reference_key(url):
    attachment = FILE_REFERENCE.fullmatch(url)
    if attachment:
        return "attachment-" + attachment[1]
    if reel_url(url):
        return urlsplit(url).path.strip("/").split("/")[-1]
    return "video-" + sha256(url.encode()).hexdigest()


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


def observed_moment(moment, start, duration):
    if (not isinstance(moment, dict) or not seconds(moment.get("at_s"))
            or not start <= moment["at_s"] < duration or not note(moment.get("observation"))):
        raise ValueError("フックや答えには、実際に確認した時刻と観察内容を指定してください")
    return {"at_s": moment["at_s"], "observation": moment["observation"].strip()}


def confirmed_hook_analysis(value, duration):
    if not isinstance(value, dict):
        raise ValueError("フック分析をJSONオブジェクトで記録してください")
    cue = observed_moment(value.get("cue"), 0, duration)
    payoff = value.get("payoff")
    if payoff is not None:
        payoff = observed_moment(payoff, cue["at_s"], duration)
    reasons = ("viewer_question", "why_keep_watching", "transferable_pattern")
    if any(not note(value.get(field)) for field in reasons):
        raise ValueError("視聴者が感じそうな問い、見続ける理由、題材を問わず使える型を記録してください")
    alternatives = value.get("alternatives", [])
    if not isinstance(alternatives, list) or any(not note(item) for item in alternatives):
        raise ValueError("伸びた別の理由の候補は文字列の配列で指定してください")
    evidence = value.get("evidence", [])
    if not isinstance(evidence, list):
        raise ValueError("反応の根拠は配列で指定してください")
    verified = []
    for item in evidence:
        if (not isinstance(item, dict) or not note(item.get("kind"))
                or item["kind"] not in PERFORMANCE_EVIDENCE
                or not note(item.get("finding")) or not note(item.get("basis"))):
            raise ValueError("反応の根拠には種類、確認した事実、取得元を指定してください")
        verified.append({field: item[field].strip() for field in ("kind", "finding", "basis")})
    result = {"cue": cue, "payoff": payoff, **{field: value[field].strip() for field in reasons},
              "alternatives": [item.strip() for item in alternatives], "evidence": verified}
    if note(value.get("limits")):
        result["limits"] = value["limits"].strip()
    return result


def confirmed_structure(value):
    if not isinstance(value, dict):
        raise ValueError("構成を確認した参考動画の分析が必要です")
    canonical_reference(value.get("url"))
    timeline = value.get("structure", {})
    if not isinstance(timeline, dict):
        raise ValueError("参考動画の構成をJSONオブジェクトで記録してください")
    duration, beats = timeline.get("duration_s"), timeline.get("beats")
    if not seconds(duration, positive=True) or not isinstance(beats, list) or not beats:
        raise ValueError("参考リールの尺と全編の構成を確認してください")
    end = 0
    for beat in beats:
        if not isinstance(beat, dict):
            raise ValueError("参考動画の場面はJSONオブジェクトで記録してください")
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
    result = {"url": value["url"], "duration_s": duration, "first_answer_s": answer,
              "visual_changes_s": cuts, "beats": beats}
    for field in ("title", "focus", "received_at"):
        if note(value.get(field)):
            result[field] = value[field]
    if "hook_analysis" in value:
        result["hook_analysis"] = confirmed_hook_analysis(value["hook_analysis"], duration)
    return result


def intake_report(value, received_at, *, video_digest=None):
    if not isinstance(value, dict):
        raise ValueError("参考動画の分析JSONを指定してください")
    if video_digest is not None and not re.fullmatch(r"[a-f0-9]{64}", video_digest):
        raise ValueError("添付動画のSHA-256が無効です")
    url = canonical_reference(value.get("url") or (f"reference://attachment/{video_digest}" if video_digest else ""))
    if FILE_REFERENCE.fullmatch(url) and url != f"reference://attachment/{video_digest}":
        raise ValueError("添付動画の登録には --video で元のファイルを指定してください")
    structure = confirmed_structure(value | {"url": url})
    beats = [{key: beat[key] for key in ("role", "start_s", "end_s", "summary")} for beat in structure["beats"]]
    observations = value.get("observations") or [
        {"variable": beat["role"], "start_s": beat["start_s"], "end_s": beat["end_s"],
         "observation": beat["summary"]} for beat in beats
    ]
    if not isinstance(observations, list) or any(not isinstance(item, dict) for item in observations):
        raise ValueError("参考動画の観察内容はJSON配列で記録してください")
    normalized = []
    for item in observations:
        start = item.get("start_s", item.get("seconds"))
        end = item.get("end_s", start)
        if (not seconds(start) or not seconds(end) or not start <= end <= structure["duration_s"]
                or not note(item.get("observation"))):
            raise ValueError("観察内容と動画内の時刻を確認してください")
        row = {"start_s": start, "end_s": end, "observation": item["observation"].strip()}
        for field in ("variable", "value"):
            if note(item.get(field)):
                row[field] = item[field].strip()
        normalized.append(row)
    report = {"url": url, "received_at": received_at, "observations": normalized,
              "structure": {"duration_s": structure["duration_s"],
                            "visual_changes_s": structure["visual_changes_s"], "beats": beats}}
    for field in ("title", "focus", "source"):
        if note(value.get(field)):
            report[field] = value[field].strip()
    if "hook_analysis" in structure:
        report["hook_analysis"] = structure["hook_analysis"]
    return report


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
