"""Apply the same treatment to each editorial plan and record independent review."""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile

from editorial import official_url
from instagram_ledger import encode, transaction
from instagram_planning import CHANGES, read_json
from instagram_treatment import caption_value, proposed_change, script_evidence
from instagram_video import fit_upload_size
from suginami_minutes import MODE, evidence_sources
from suginami_quality import quality_passes


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        draft = Path(folder) / path.name
        draft.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        draft.replace(path)


@contextmanager
def plan_lock(folder):
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def sha256(path):
    with path.open("rb") as handle:
        digest = hashlib.sha256()
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def approved_video_plan(folder, artifact):
    plan = folder / "video-plan.json"
    return read_json(plan) if plan.is_file() and sha256(plan) == artifact.get("plan_sha256") else {}


def posting_caption(approved, title, sources, credits):
    if not approved:
        return None
    supplied = approved.get("post_caption")
    if isinstance(supplied, str) and supplied.strip():
        return supplied
    narration = "\n".join(scene["narration_text"].strip() for scene in approved.get("scenes", [])
                          if scene.get("kind") == "explanation" and scene.get("narration_text"))
    references = "出典\n" + "\n".join(sources) if sources else ""
    return "\n\n".join(part for part in (approved.get("title", "").strip() or title, narration,
                                         references, credits) if part)


def selected_plan(db, plan_id):
    from instagram_planning import instructions

    row = db.execute("SELECT experiment_id FROM plans WHERE id=?", (plan_id,)).fetchone()
    if row is None:
        raise ValueError("指定された計画IDがありません")
    return next(item for item in instructions(db, row["experiment_id"]) if item["plan_id"] == plan_id)


def apply_treatment(plan, instructions):
    change = instructions["change"]
    key = change["variable"]
    treated = plan | {"council_label": "杉並区議会", "caption_style": {},
                      "instagram_experiment": instructions}
    if "kind" not in change:
        before, after, _ = CHANGES[key]
        if (change["from"], change["to"]) != (before, after):
            raise ValueError("計画の字幕変更を確認してください")
    else:
        change = proposed_change(change)
        if change["kind"] == "script":
            if plan.get("source_mode") != MODE:
                raise ValueError("台本の実験には会議録方式を使用してください")
            return treated | {"treatment_evidence": script_evidence(plan, change)}
    return treated | {"caption_style": {key: caption_value(key, change["to"])}}


def require_unpublished(db, plan_id):
    status = db.execute("SELECT status FROM plans WHERE id=?", (plan_id,)).fetchone()[0]
    if status == "ready" or db.execute("SELECT 1 FROM experiment_posts WHERE plan_id=?", (plan_id,)).fetchone():
        raise ValueError("審査承認済みまたは公開済みの制作物は既存の記録を確認してください")


def production_artifact(plan, applied, video, producer):
    artifact = {"plan": applied.name, "video": video.name, "producer": producer,
                "plan_sha256": sha256(applied), "video_sha256": sha256(video),
                "credits": plan.get("music_and_map_credits", "")}
    if plan.get("source_mode") == MODE:
        artifact["source_mode"] = MODE
    if "production_style" in plan:
        artifact["production_style"] = plan["production_style"]
    return artifact


def record_render(db, plan_id, folder, plan, staged_video, producer):
    applied, video = folder / "video-plan.json", folder / "final.mp4"
    with transaction(db):
        require_unpublished(db, plan_id)
        write_json(applied, plan)
        staged_video.replace(video)
        artifact = production_artifact(plan, applied, video, producer)
        db.execute("UPDATE plans SET status='review', artifact_json=?, review_json=NULL WHERE id=?",
                   (encode(artifact), plan_id))
    return artifact


def render(db, plan_id, input_path, root, producer, font=None):
    from make_video import make_video

    instruction = selected_plan(db, plan_id)
    plan = read_json(input_path)
    minutes_mode = plan.get("source_mode") == MODE
    if instruction["topic_id"].startswith("minutes-") != minutes_mode:
        raise ValueError("制作方式を登録済み計画の出典に揃えてください")
    if minutes_mode:
        evidence = plan["source_evidence"]
        if (evidence_sources(evidence) != instruction["sources"]
                or evidence["agenda_heading"].strip() != instruction["title"]):
            raise ValueError("通告・会議録の出典を登録済み計画と揃えてください")
        if any(plan.get(key) for key in ("demo", "cuts", "opening_video")):
            raise ValueError("会議録から制作する動画には録画の素材を指定できません")
    else:
        if plan.get("demo") or not plan.get("opening_video"):
            raise ValueError("杉並区の権利を確認した冒頭映像をopening_videoに指定してください")
        cuts_path = (input_path.parent / plan["cuts"]).resolve(strict=True)
        cuts = read_json(cuts_path)
        if cuts.get("status") != "verified_clips" or {row["role"] for row in cuts["scenes"]} != {"question", "answer"}:
            raise ValueError("editorial.py finish で公式資料と照合済みの質問・答弁が必要です")
        if cuts.get("question_id") != instruction["topic_id"]:
            raise ValueError("制作プランの質問IDが実験で割り当てた議題と一致しません")
        for clip in cuts["scenes"]:
            official_url(clip["source_url"], "suginami")
            if not clip.get("media_sha256") or not clip.get("fact_ids"):
                raise ValueError("元録画のハッシュと照合した出典IDが必要です")
    folder = root.resolve() / plan_id
    with plan_lock(folder):
        require_unpublished(db, plan_id)
        treated = apply_treatment(plan, instruction)
        media_paths = () if minutes_mode else ("cuts", "opening_video")
        for field in media_paths:
            treated[field] = os.path.relpath((input_path.parent / plan[field]).resolve(), folder)
        for scene in treated["scenes"]:
            if scene.get("narration"):
                scene["narration"] = os.path.relpath((input_path.parent / scene["narration"]).resolve(), folder)
        with tempfile.TemporaryDirectory(dir=folder) as path:
            stage = Path(path)
            staged_plan = stage / "video-plan.json"
            relocatable = json.loads(encode(treated))
            for field in media_paths:
                relocatable[field] = "../" + treated[field]
            for scene in relocatable["scenes"]:
                if scene.get("narration"):
                    scene["narration"] = "../" + scene["narration"]
            write_json(staged_plan, relocatable)
            make_video(staged_plan, stage / "final.mp4", font)
            staged_video = stage / "final.mp4"
            fit_upload_size(staged_video)
            return record_render(db, plan_id, folder, treated, staged_video, producer)


def review(db, plan_id, root, report):
    selected_plan(db, plan_id)
    folder = root.resolve() / plan_id
    with plan_lock(folder), transaction(db):
        row = db.execute("SELECT artifact_json, status, review_json FROM plans WHERE id=?", (plan_id,)).fetchone()
        if row["status"] == "ready" and json.loads(row["review_json"]) == report:
            return {"plan_id": plan_id, "status": "ready"}
        if row["status"] != "review":
            raise ValueError("レビュー待ちの制作物を指定してください")
        artifact = json.loads(row["artifact_json"])
        status = "ready" if review_passes(artifact, folder, report) else "production"
        db.execute("UPDATE plans SET status=?, review_json=? WHERE id=?", (status, encode(report), plan_id))
    return {"plan_id": plan_id, "status": status}


def review_passes(artifact, folder, report):
    reviewer = report.get("reviewer", "")
    if not reviewer.strip() or reviewer.strip() == artifact["producer"]:
        raise ValueError("制作者と異なるレビュアーを指定してください")
    for field in ("plan", "video"):
        digest = sha256(folder / artifact[field])
        if digest != artifact[f"{field}_sha256"] or digest != report.get(f"{field}_sha256"):
            raise ValueError("レビュー対象の版と制作物のSHA-256が一致しません")
    checks = report.get("checks", {})
    notes = report.get("notes", "")
    if any(type(checks.get(key)) is not bool for key in ("official_facts", "treatment", "playback")) or not notes.strip():
        raise ValueError("事実、変更の反映、再生の各確認と、審査所見を記録してください")
    required = ("official_facts", "treatment", "playback")
    if artifact.get("source_mode") == MODE:
        required += ("question_notice", "official_minutes")
        if any(type(checks.get(key)) is not bool for key in required):
            raise ValueError("一般質問通告と公式会議録の両方の確認結果を記録してください")
    plan = approved_video_plan(folder, artifact)
    if plan.get("content_profile") is not None:
        required += ("content_profile",)
        if type(checks.get("content_profile")) is not bool:
            raise ValueError("完成動画の内容記録と時刻の照合結果を記録してください")
    if "quality_criteria" in plan and not quality_passes(plan, report):
        return False
    return all(checks[key] for key in required)
