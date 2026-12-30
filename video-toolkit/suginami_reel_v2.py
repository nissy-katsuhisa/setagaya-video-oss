"""Finish a Suginami Reel V2 package and register it for independent review."""
from datetime import date, datetime, time
from hashlib import sha256 as sha256_bytes
from fractions import Fraction
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from instagram_planning import read_json
from instagram_content import validate_content_profile
from instagram_ledger import JST, encode, transaction
from instagram_reference import production_story
from instagram_production import (
    plan_lock, production_artifact, record_render, require_unpublished, review_passes,
    selected_plan, sha256, write_json,
)
from instagram_video import fit_upload_size
from suginami_minutes import MODE, evidence_sources, text_field
from suginami_opus import OPUS
from suginami_quality import owner_criteria, quality_review_request


STYLE = "suginami-reel-v2"
VOICE = {"model": "gemini-3.8-flash-tts", "voice": "Charon", "tempo": 1.2}
CHECK_CAPTIONS = Path(__file__).parent / ".claude/skills/suginami-reel-v2/scripts/check_captions.py"


ASTRA = "gpt-6.3-astra"
ASTRA_PROVENANCE = "astra-model-provenance.json"
ASTRA_ATTEMPT = "codex-astra-attempt.json"
OPUS_PROVENANCE = "opus-model-provenance.json"


def astra_task(execution):
    if not isinstance(execution, str) or not re.fullmatch(r"[a-f0-9]{32}", execution):
        raise ValueError("Codex制作の実行IDを確認してください")
    return f"/root/astra_scene_{execution}"


def astra_authorship(authorship, plan_id):
    try:
        return (authorship.get("requested_model") == ASTRA
                and authorship.get("actual_models") == [ASTRA]
                and authorship.get("execution") == "codex-subagent"
                and authorship.get("completed") is True
                and authorship.get("plan_id") == plan_id
                and isinstance(plan_id, str) and bool(re.fullmatch(r"suginami-\d{4}-\d{2}-\d{2}-[12]", plan_id))
                and authorship.get("agent_task") == astra_task(authorship.get("execution_id")))
    except (AttributeError, ValueError):
        return False


def opus_authorship(authorship):
    return (authorship.get("requested_model") == OPUS
            and authorship.get("actual_models") == [OPUS]
            and authorship.get("completed") is True)


def approved_v2(artifact, plan):
    authorship = plan.get("authorship") or {}
    plan_id = (plan.get("instagram_experiment") or {}).get("plan_id")
    return (artifact.get("production_style") == STYLE == plan.get("production_style")
            and (opus_authorship(authorship) or astra_authorship(authorship, plan_id)))


def probe(path):
    completed = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    )
    return json.loads(completed.stdout)


def media_duration(package):
    silent = probe(package / "silent.mp4")
    mix = probe(package / "mix.m4a")
    if len(silent["streams"]) != 1 or len(mix["streams"]) != 1:
        raise ValueError("無音の3D映像と、ナレーションを含む音声を別々に用意してください")
    picture, audio = silent["streams"][0], mix["streams"][0]
    video_seconds = float(silent["format"]["duration"])
    audio_seconds = float(mix["format"]["duration"])
    if (picture["codec_name"] != "h264" or (picture.get("width"), picture.get("height")) != (1080, 1920)
            or Fraction(picture["avg_frame_rate"]) != 30 or audio["codec_name"] != "aac"
            or audio["sample_rate"] != "48000" or not 0 < video_seconds
            or not 0 < audio_seconds or abs(video_seconds - audio_seconds) > 0.18):
        raise ValueError("V2の映像寸法・fps・音声形式・映像と音声の尺を確認してください")
    return video_seconds


def package_plan(package, instruction):
    metadata = read_json(package / "package.json")
    evidence = read_json(package / "evidence.json")
    model_record = package / ASTRA_PROVENANCE
    authorship = read_json(model_record if model_record.exists() else package / OPUS_PROVENANCE)
    if (not instruction["topic_id"].startswith("minutes-") or evidence_sources(evidence) != instruction["sources"]
            or evidence["agenda_heading"].strip() != instruction["title"]):
        raise ValueError("通告と会議録の出典を登録済み議題に揃えてください")
    if model_record.exists():
        if (package / OPUS_PROVENANCE).exists() or not astra_authorship(authorship, instruction["plan_id"]):
            raise ValueError("当日計画のCodex Astra 6.3制作記録を確認してください")
        attempt = read_json(package / ASTRA_ATTEMPT)
        if (attempt.get("status") != "rendered"
                or any(attempt.get(key) != authorship[key]
                       for key in ("plan_id", "requested_model", "execution_id", "agent_task"))):
            raise ValueError("保存済みのAstra制作枠と完了記録が一致しません")
    elif not opus_authorship(authorship):
        raise ValueError("Claude Opus 5.5 の完了済みモデル記録を確認してください")
    if metadata.get("narration_voice") != VOICE:
        raise ValueError("Gemini Charon の1.2倍速を使用してください")
    if metadata.get("change") != instruction["change"]:
        raise ValueError("3D動画に適用した変更を登録済みの仮説に揃えてください")
    narration = (package / "narration-display.txt").read_text(encoding="utf-8").strip()
    if not narration or not (package / "narration-reading.txt").read_text(encoding="utf-8").strip():
        raise ValueError("表示用原稿と読み上げ用原稿を記録してください")
    if not (package / "opus-brief.md").read_text(encoding="utf-8").strip():
        raise ValueError("モデルに渡した制作指示を記録してください")
    scene = package / "scene"
    if not scene.is_dir() or not any(path.is_file() for path in scene.rglob("*")):
        raise ValueError("制作担当が作成したThree.jsシーンのソースを記録してください")
    credits = text_field(metadata, "credits")
    draft = text_field({"caption": (package / "post-caption.txt").read_text(encoding="utf-8")}, "caption")
    if re.search(r"https?://", draft, re.IGNORECASE):
        raise ValueError("投稿文案は短い本文にまとめ、出典URLは evidence.json に記録してください")
    meeting = date.fromisoformat(evidence["meeting_date"])
    meeting_day = f"{meeting.year}年{meeting.month}月{meeting.day}日"
    questioner = text_field(evidence, "questioner")
    source_line = f"出典　杉並区議会 会議録（{meeting_day}・{questioner}）"
    caption = "\n\n".join((draft, source_line))
    if "public_credits" in metadata:
        caption += "\n\n" + text_field(metadata, "public_credits")
    if len(caption) > 2200:
        raise ValueError("出典と必要な権利表記を含めて投稿文を2200文字以内にしてください")
    duration = media_duration(package)
    content = validate_content_profile(metadata.get("content_profile"), duration)
    story = {}
    if references := instruction.get("reference_structures"):
        story["story_plan"] = production_story(metadata.get("story_plan"), references)
    details = metadata.get("treatment_evidence")
    if not isinstance(details, list) or not details or any(
        not isinstance(item, dict) or type(item.get("start_s")) not in (int, float)
        or type(item.get("end_s")) not in (int, float)
        or not 0 <= item["start_s"] < item["end_s"] <= duration
        or not isinstance(item.get("description"), str) or not item["description"].strip()
        for item in details
    ):
        raise ValueError("変更を適用した画面または発話の時刻と内容を記録してください")
    return {"title": text_field(metadata, "title"), "source_mode": MODE, "source_evidence": evidence,
            "production_style": STYLE, "narration_voice": VOICE, "authorship": authorship,
            "music_and_map_credits": credits, "post_caption": caption,
            "instagram_experiment": instruction, "treatment_evidence": details,
            "quality_criteria": owner_criteria(),
            "duration_seconds": duration, "content_profile": content, **story,
            "scenes": [{"kind": "explanation", "narration_text": narration}]}


def render_package(package, instruction, stage):
    from suginami_motion import scan_flicker

    plan = package_plan(package, instruction)
    output = stage / "final.mp4"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", "silent.mp4", "-i", "mix.m4a",
         "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "-1", "-map_chapters", "-1",
         "-vf", "ass=captions.ass:fontsdir=fonts", "-filter_threads", "2", "-threads", "4",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(output)],
        cwd=package, check=True,
    )
    fit_upload_size(output)
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(output),
         "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"], check=True,
    )
    shutil.copyfile(package / "captions.ass", stage / "captions.ass")
    if (package / "fonts").is_dir():
        shutil.copytree(package / "fonts", stage / "fonts")
    inspection = subprocess.run(
        [sys.executable, str(CHECK_CAPTIONS), str(stage)], capture_output=True, text=True,
    )
    if inspection.returncode:
        raise ValueError("V2の字幕を修正してください。 " + inspection.stderr.strip())
    plan["caption_inspection"] = inspection.stdout.strip()
    plan["flicker_intervals_s"] = scan_flicker(package / "silent.mp4")
    provenance = ASTRA_PROVENANCE if plan["authorship"]["requested_model"] == ASTRA else OPUS_PROVENANCE
    plan["package_hashes"] = {name: sha256(package / name) for name in (
        "silent.mp4", "mix.m4a", "captions.ass", provenance)}
    return plan, output


def finish(db, plan_id, package, production, producer):
    instruction = selected_plan(db, plan_id)
    folder = production.resolve() / plan_id
    with plan_lock(folder):
        require_unpublished(db, plan_id)
        with tempfile.TemporaryDirectory(dir=folder) as job:
            plan, output = render_package(package, instruction, Path(job))
            return record_render(db, plan_id, folder, plan, output, producer)


def replacement_base(db, local, plan_id, now):
    instruction = selected_plan(db, plan_id)
    today = now.astimezone(JST)
    day = instruction["planned_date"]
    if day < today.date().isoformat() or (day == today.date().isoformat() and today.time() >= time(18)):
        raise ValueError("公開枠の開始前にV2差し替えを審査・登録してください")
    publishing = local / "publishing"
    if (any((publishing / "instagram-api").glob(f"{day}_*.json"))
            or (publishing / "instagram-publications" / f"{plan_id}.json").is_file()):
        raise ValueError("当日の公開処理が始まっています")
    for schedule in (publishing / "standalone-publications").glob("*/scheduled.json"):
        if read_json(schedule).get("jst_date") == day:
            raise ValueError("当日は日付指定の個別予約があるため、その予約の審査済み素材を更新してください")
    row = db.execute("""
        SELECT p.status, p.artifact_json, p.review_json, ep.post_id
        FROM plans p LEFT JOIN experiment_posts ep ON ep.plan_id=p.id WHERE p.id=?
    """, (plan_id,)).fetchone()
    if row["status"] != "ready" or not row["artifact_json"] or not row["review_json"] or row["post_id"] is not None:
        raise ValueError("審査済み・未公開の既存予約を指定してください")
    return instruction, json.loads(row["artifact_json"]), json.loads(row["review_json"])


def stage_replacement(db, local, plan_id, producer, *, now=None):
    selected_plan(db, plan_id)
    active = local / "publishing" / "experiments" / plan_id
    editorial = local / "editorial" / plan_id
    versions = editorial / "v2-replacements"
    versions.mkdir(parents=True, exist_ok=True)
    with plan_lock(active), tempfile.TemporaryDirectory(dir=versions) as job:
        instruction, current, _ = replacement_base(db, local, plan_id, now or datetime.now(JST))
        stage = Path(job)
        plan, video = render_package(editorial / "v2", instruction, stage)
        applied = stage / "video-plan.json"
        write_json(applied, plan)
        artifact = production_artifact(plan, applied, video, producer)
        candidate = artifact["plan_sha256"]
        request = {
            "plan_id": plan_id, "planned_date": instruction["planned_date"], "artifact": artifact,
            "replaces": current, "caption_sha256": sha256_bytes(plan["post_caption"].encode()).hexdigest(),
            "content_profile": plan["content_profile"], **quality_review_request(plan),
        }
        if "story_plan" in plan:
            request["story_plan"] = plan["story_plan"]
        destination = versions / candidate
        destination.mkdir()
        for path in (applied, video):
            path.replace(destination / path.name)
        write_json(destination / "review-request.json", request)
        return {"status": "replacement_review", "candidate": candidate,
                "review_request": str(destination / "review-request.json"), **artifact}


def approve_replacement(db, local, plan_id, candidate, report, *, now=None):
    if not re.fullmatch(r"[0-9a-f]{64}", candidate):
        raise ValueError("差し替え候補の制作計画SHA-256を指定してください")
    selected_plan(db, plan_id)
    active = local / "publishing" / "experiments" / plan_id
    version = local / "editorial" / plan_id / "v2-replacements" / candidate
    with plan_lock(active), transaction(db):
        instruction, current, previous_review = replacement_base(db, local, plan_id, now or datetime.now(JST))
        request = read_json(version / "review-request.json")
        artifact = request["artifact"]
        report_caption = report.get("caption_sha256")
        if (request["plan_id"] != plan_id or request["planned_date"] != instruction["planned_date"]
                or artifact.get("production_style") != STYLE or artifact.get("plan_sha256") != candidate
                or artifact.get("plan") != "video-plan.json" or artifact.get("video") != "final.mp4"
                or request["replaces"] != current or report_caption != request["caption_sha256"]):
            raise ValueError("投稿枠・元の承認版・差し替え版のハッシュが一致しません")
        approved = read_json(version / "video-plan.json")
        if (approved.get("instagram_experiment") != instruction
                or sha256_bytes(approved["post_caption"].encode()).hexdigest() != report_caption):
            raise ValueError("差し替え候補の投稿文または制作条件が変わっています")
        if not review_passes(artifact, version, report) or report.get("checks", {}).get("caption_sources") is not True:
            raise ValueError("独立審査を通過した差し替え版を指定してください")
        prior = version / "previous-approval"
        prior.mkdir(exist_ok=True)
        for key in ("plan", "video"):
            path = active / current[key]
            if sha256(path) != current[f"{key}_sha256"]:
                raise ValueError("保存されている予約版と既存の承認記録が一致しません")
            shutil.copyfile(path, prior / path.name)
        handoff = active / "publication-handoff.json"
        if handoff.is_file():
            shutil.copyfile(handoff, prior / handoff.name)
        write_json(prior / "approval.json", {"artifact": current, "review": previous_review})
        write_json(version / "independent-review.json", report)
        for key in ("plan", "video"):
            path = version / artifact[key]
            with tempfile.TemporaryDirectory(dir=active) as tmp:
                staged = Path(tmp) / path.name
                shutil.copyfile(path, staged)
                staged.replace(active / path.name)
        db.execute("UPDATE plans SET artifact_json=?, review_json=? WHERE id=?",
                   (encode(artifact), encode(report), plan_id))
    return {"status": "ready", "plan_id": plan_id, "planned_date": instruction["planned_date"],
            "video_sha256": artifact["video_sha256"]}
