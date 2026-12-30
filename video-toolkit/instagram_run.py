"""Coordinate cloud state, official intake, production, and independent review."""
import argparse
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from urllib.error import URLError

import editorial
import gemini_tts
from instagram_cloud import Storage, local_receipts, restore, save
from instagram_ledger import JST, ledger
from instagram_loop import run
from instagram_planning import read_json
from instagram_production import approved_video_plan, plan_lock, posting_caption, render, review, selected_plan, write_json
from suginami_cloud_astra import claim_astra, render_astra
from suginami_cloud_opus import HOST_FAILURES, cloud_opus
from suginami_sources import discover, download
from suginami_minutes import MODE, evidence_sources, text_field, verified_topics
from suginami_quality import needs_quality_update, owner_criteria, quality_review_request
from suginami_reel_v2 import STYLE, approve_replacement, stage_replacement
from suginami_reel_v2 import finish as finish_v2


def locations(local):
    return (local / "publishing" / "social.sqlite3", local / "publishing" / "experiments",
            local / "collection" / "suginami", local / "publishing" / "suginami-topics.json")


def work_orders(db, root, *, day=None):
    rows = db.execute("""
        SELECT p.id, p.status, p.experiment_id, p.artifact_json, x.post_id
        FROM plans p LEFT JOIN experiment_posts x ON x.plan_id=p.id
        WHERE ? IS NULL OR p.planned_date=?
        ORDER BY p.planned_date, p.slot
    """, (day, day))
    ready = []
    open_ = []
    criteria = owner_criteria()
    for row in rows:
        if row["post_id"]:
            continue
        entry = selected_plan(db, row["id"])
        folder = root / row["id"]
        write_json(folder / "production.json", entry | {"quality_criteria": criteria})
        if row["status"] in {"review", "ready"}:
            artifact = json.loads(row["artifact_json"])
            plan = approved_video_plan(folder, artifact)
            planned_day = date.fromisoformat(entry["planned_date"])
            if artifact.get("production_style") == STYLE and needs_quality_update(plan, planned_day):
                action = "replace_ready" if row["status"] == "ready" else "produce"
                open_.append({"plan_id": row["id"], "action": action, "reason": "quality_criteria_updated"})
                continue
        if row["status"] == "review":
            request = entry | {"artifact": artifact}
            if "content_profile" in plan:
                request["content_profile"] = plan["content_profile"]
            request.update(quality_review_request(plan))
            if "story_plan" in plan:
                request["story_plan"] = plan["story_plan"]
            write_json(folder / "review-request.json", request)
            open_.append({"plan_id": row["id"], "action": "independent_review"})
        elif row["status"] == "ready":
            credits = artifact.get("credits", "")
            handoff = {"plan_id": row["id"], "planned_date": entry["planned_date"],
                       "title": plan.get("title") or entry["title"], "path": artifact["video"],
                       "sha256": artifact["video_sha256"], "credits": credits,
                       "caption": posting_caption(plan, entry["title"], entry["sources"], credits),
                       "hypothesis": entry["hypothesis"]}
            write_json(folder / "publication-handoff.json", handoff)
            ready.append(handoff)
        else:
            open_.append({"plan_id": row["id"], "action": "produce", "topic_id": entry["topic_id"]})
    return {"work": open_, "ready": ready}


def occupied_slot(publishing, day):
    if any((publishing / "instagram-api").glob(f"{day}_*.json")):
        return True
    return any(read_json(path).get("jst_date") == day
               for path in (publishing / "standalone-publications").glob("*/scheduled.json"))


def cloud_cycle(local, store, *, refresh=True, anchor=None, minutes_topics=None, hypothesis=None, daily=False):
    restored = restore(local, store)
    receipts = local_receipts(local, store)
    database, production, sources, queue = locations(local)
    now = datetime.now(timezone.utc)
    day = now.astimezone(JST).date().isoformat()
    publishing = local / "publishing"
    occupied = daily and occupied_slot(publishing, day)
    gathered = None
    if minutes_topics is not None:
        queue = local / "publishing" / "suginami-minutes-topics.json"
        try:
            document = read_json(minutes_topics)
            topics = verified_topics(document)
            if topics:
                write_json(local / "editorial" / "suginami-minutes-topics.json", document)
            gathered = {"source_mode": MODE, "verified_candidates": len(topics)}
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            topics = []
            gathered = {"source_mode": MODE, "status": "source_unavailable"}
        write_json(queue, {"topics": topics})
    elif refresh:
        try:
            gathered = discover(sources, queue)
        except (OSError, ValueError, ImportError) as error:
            gathered = {"status": "source_unavailable", "reason": str(error)}
    args = SimpleNamespace(command="cycle", topics=queue, references=local / "reel-analysis", anchor=anchor,
                           receipts=local / "publishing" / "instagram-publications", d1_api=True,
                           wrangler_database=None, wrangler_config=None, d1_query=None, site_checkout=None,
                           hypothesis=hypothesis, require_hypothesis=minutes_topics is not None,
                           content_root=publishing, daily=daily, occupied_dates=(day,) if occupied else ())
    with ledger(database) as db:
        outcome = run(db, args, now)
        work = work_orders(db, production, day=day if daily else None)
        if outcome["planning"].get("publication_occupied"):
            work["work"] = []
    saved = save(local, store)
    return {"restored": restored, "received": receipts, "sources": gathered, "cycle": outcome,
            **work, "saved": saved}


def gather_plan(local, plan_id):
    database, _, collection, _ = locations(local)
    with ledger(database) as db:
        plan = selected_plan(db, plan_id)
    recording = download(collection, plan["topic_id"])
    return {"plan": plan, "recording": recording, "input": str(collection)}


def editorial_packet(local, plan_id, evidence):
    database, _, collection, _ = locations(local)
    with ledger(database) as db:
        plan = selected_plan(db, plan_id)
    target = local / "editorial" / plan_id
    clips = read_json(evidence)["clips"]
    if len(clips) != 2 or {clip["role"] for clip in clips} != {"question", "answer"} or any(
            not clip.get("quote", "").strip() or clip["question_id"] != plan["topic_id"] for clip in clips):
        raise ValueError("同じ議題の質問・答弁を各1件、元録画の秒数と実際の発言を記録してください")
    args = SimpleNamespace(data=collection, out=target, date=[], topic=[], ward="suginami",
                           question_id=plan["topic_id"], verified=evidence)
    editorial.prepare(args)
    write_json(target / "evidence.json", {"clips": clips})
    return {"plan_id": plan_id, "folder": str(target), "instructions": str(target / "prompt.md")}


def shared_opening(local):
    path = local / "assets" / "suginami-opening.mp4"
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent) as folder:
            output = Path(folder) / path.name
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
                            "-i", "color=c=0x48695f:s=1080x1920:r=30", "-t", "5", "-threads", "2",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)], check=True)
            output.replace(path)
    return path


def narration(text, path, engine):
    if engine == "gemini":
        gemini_tts.render(text, path, model=os.environ.get("GEMINI_TTS_MODEL") or gemini_tts.DEFAULT_MODEL,
                          voice=os.environ.get("GEMINI_TTS_VOICE") or gemini_tts.DEFAULT_VOICE, tempo=1.0)
        return
    import pyopenjtalk
    import numpy as np

    samples, rate = pyopenjtalk.tts(text)
    pcm = np.clip(samples, -32768, 32767).astype("<i2").tobytes()
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        output = Path(folder) / path.name
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", str(rate),
                        "-ac", "1", "-i", "pipe:0", "-af", "loudnorm=I=-17:TP=-2:LRA=7",
                        "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(output)], input=pcm, check=True)
        output.replace(path)


def narration_settings(production, experiment_id, engine):
    folder = production / experiment_id
    if engine == "gemini":
        profile = {"engine": engine, "model": os.environ.get("GEMINI_TTS_MODEL") or gemini_tts.DEFAULT_MODEL,
                   "voice": os.environ.get("GEMINI_TTS_VOICE") or gemini_tts.DEFAULT_VOICE}
    else:
        profile = {"engine": engine, "voice": "Mei Normal",
                   "credit": "合成音声：HTS Voice Mei © Nagoya Institute of Technology（CC BY 3.0） "
                             "https://creativecommons.org/licenses/by/3.0/"}
    path = folder / "narration.json"
    with plan_lock(folder):
        if path.is_file() and read_json(path) != profile:
            raise ValueError("同じ実験の2本には保存済みと同じ音声設定を使ってください")
        write_json(path, profile)
    return profile


def finish_candidate(local, plan_id, producer, font, engine):
    from make_video import check_audio

    database, production, _, _ = locations(local)
    target = local / "editorial" / plan_id
    model_result = read_json(target / "result.json")
    with ledger(database) as db:
        plan = selected_plan(db, plan_id)
        if editorial.finish(target, model_result, refresh_video_plan=True) != "verified_clips":
            raise ValueError("確認済みの質問と答弁を制作計画に揃えてください")
        base = read_json(target / "video-plan.json")
        voice = narration_settings(production, plan["experiment_id"], engine)
        evidence = {item["id"]: item for item in read_json(target / "evidence.json")["clips"]}
        for index, (scene, authored) in enumerate(zip(base["scenes"], model_result["scenes"])):
            if scene["kind"] != authored["kind"]:
                raise ValueError("既存の制作プランと構成案の場面が一致しません")
            if scene.get("clip_id"):
                quote = evidence[scene["clip_id"]]
                # Verify the source excerpt separately. The visible caption is the concise authored label.
                scene["subtitles"] = [{"text": authored["caption"], "start_s": 0,
                                       "end_s": min(quote["end_s"] - quote["start_s"], 4)}]
            else:
                audio_path = target / f"narration-{index}.wav"
                narration(authored["audio"], audio_path, engine)
                scene["narration"] = audio_path.name
                scene["narration_text"] = authored["audio"]
                length = 3 if scene["kind"] == "hook" else min(check_audio(audio_path), 4)
                scene["subtitles"] = [{"text": authored["caption"], "start_s": 0, "end_s": length}]
        base["opening_video"] = os.path.relpath(shared_opening(local), target)
        base["narration_voice"] = voice
        if voice.get("credit"):
            base["music_and_map_credits"] = "\n".join(filter(None, (base.get("music_and_map_credits"), voice["credit"])))
        path = target / "render-input.json"
        write_json(path, base)
        result = render(db, plan_id, path, production, producer, font)
        work_orders(db, production)
        return result



def minutes_candidate(local, plan_id, script, producer, font, engine):
    from make_video import check_audio

    database, production, _, _ = locations(local)
    instruction = read_json(script)
    evidence = instruction["evidence"]
    urls = evidence_sources(evidence)
    authored = instruction["scenes"]
    kinds = [scene["kind"] for scene in authored]
    if (kinds[:2] != ["hook", "question"] or kinds[-1] != "answer"
            or "explanation" not in kinds or any(kind != "explanation" for kind in kinds[2:-1])):
        raise ValueError("冒頭、質問、解説、答弁の順に構成してください")
    target = local / "editorial" / plan_id
    with ledger(database) as db:
        plan = selected_plan(db, plan_id)
        if urls != plan["sources"] or evidence["agenda_heading"].strip() != plan["title"]:
            raise ValueError("台本の出典・議題を登録済み計画と揃えてください")
        voice = narration_settings(production, plan["experiment_id"], engine)
        write_json(target / "minutes-script.json", instruction)
        scenes = []
        for index, authored_scene in enumerate(authored):
            audio_path = target / f"narration-{index}.wav"
            speech = text_field(authored_scene, "audio")
            narration(speech, audio_path, engine)
            scene = {"kind": authored_scene["kind"], "title": text_field(authored_scene, "title"),
                     "narration": audio_path.name, "narration_text": speech}
            if scene["kind"] == "hook":
                scene["motif"] = authored_scene.get("motif", "document")
            else:
                scene["diagram"] = authored_scene["diagram"]
            duration = min(check_audio(audio_path), 3 if scene["kind"] == "hook" else 4)
            scene["subtitles"] = [{"text": text_field(authored_scene, "caption"), "start_s": 0, "end_s": duration}]
            scenes.append(scene)
        base = {"title": text_field(instruction, "title"), "source_mode": MODE, "source_evidence": evidence,
                "scenes": scenes, "narration_voice": voice,
                "music_and_map_credits": voice.get("credit", "AIによる合成ナレーションを使用")}
        path = target / "minutes-render-input.json"
        write_json(path, base)
        result = render(db, plan_id, path, production, producer, font)
        work_orders(db, production)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", type=Path, default=Path("local"))
    cli.add_argument("--secret-stdin", action="store_true")
    commands = cli.add_subparsers(dest="action", required=True)
    tick = commands.add_parser("cycle")
    source_mode = tick.add_mutually_exclusive_group()
    source_mode.add_argument("--skip-discovery", action="store_true")
    source_mode.add_argument("--minutes-topics", type=Path, help="通告と公式会議録を照合した議題JSON")
    tick.add_argument("--anchor", type=date.fromisoformat)
    tick.add_argument("--hypothesis", type=Path, help="定期タスクを担当するモデルが提案した仮説JSON")
    tick.add_argument("--daily", action="store_true", help="日本時間の当日枠を1本だけ計画する")
    commands.add_parser("orders")
    source = commands.add_parser("gather")
    source.add_argument("plan_id")
    packet = commands.add_parser("prepare")
    packet.add_argument("plan_id")
    packet.add_argument("evidence", type=Path)
    video = commands.add_parser("render")
    video.add_argument("plan_id")
    video.add_argument("--producer", required=True)
    video.add_argument("--font", type=Path)
    video.add_argument("--voice-engine", choices=("gemini", "openjtalk"), default="gemini")
    minutes = commands.add_parser("render-minutes")
    minutes.add_argument("plan_id")
    minutes.add_argument("script", type=Path)
    minutes.add_argument("--producer", required=True)
    minutes.add_argument("--font", type=Path)
    minutes.add_argument("--voice-engine", choices=("gemini", "openjtalk"), default="gemini")
    v2 = commands.add_parser("finish-v2", help="杉並リールV2を合成・検査して独立審査に渡す")
    v2.add_argument("plan_id")
    v2.add_argument("--producer", required=True)
    v2.add_argument("--replace-ready", action="store_true", help="承認済みの既存予約のV2候補を独立審査に渡す")
    fallback = commands.add_parser("cloud-opus", help="既に完成しているCloud Opusシーンの描画再開専用")
    fallback.add_argument("plan_id")
    fallback.add_argument("--windows", choices=HOST_FAILURES, required=True)
    fallback.add_argument("--mac", choices=HOST_FAILURES, required=True)
    fallback.add_argument("--three", type=Path, required=True)
    astra_claim = commands.add_parser("claim-astra", help="当日枠のCodex Astra制作を一度だけ確保")
    astra_claim.add_argument("plan_id")
    astra_claim.add_argument("--windows", choices=HOST_FAILURES, required=True)
    astra_claim.add_argument("--mac", choices=HOST_FAILURES, required=True)
    astra_render = commands.add_parser("render-astra", help="完了したCodex Astra制作を記録しCloudで描画")
    astra_render.add_argument("plan_id")
    astra_render.add_argument("--agent-task", required=True)
    astra_render.add_argument("--three", type=Path, required=True)
    checked = commands.add_parser("review")
    checked.add_argument("plan_id")
    checked.add_argument("report", type=Path)
    checked.add_argument("--replace-ready", metavar="CANDIDATE_SHA256", help="独立審査済みのV2で既存予約を差し替える")
    args = cli.parse_args()
    local = args.local.resolve()
    database, production, _, _ = locations(local)
    try:
        if args.action == "cycle":
            if (args.hypothesis or args.daily) and not args.minutes_topics:
                raise ValueError("--hypothesis と --daily は --minutes-topics と一緒に使ってください")
            secret = sys.stdin.readline().rstrip("\r\n") if args.secret_stdin else os.environ.get("SUGINAMI_SITES_SERVICE_TOKEN")
            outcome = cloud_cycle(local, Storage(secret), refresh=not args.skip_discovery,
                                  anchor=args.anchor, minutes_topics=args.minutes_topics, daily=args.daily,
                                  hypothesis=read_json(args.hypothesis) if args.hypothesis else None)
        elif args.action == "cloud-opus":
            secret = sys.stdin.readline().rstrip("\r\n") if args.secret_stdin else os.environ.get("SUGINAMI_SITES_SERVICE_TOKEN")
            outcome = cloud_opus(local, Storage(secret), args.plan_id, args.windows, args.mac, args.three)
        elif args.action in ("claim-astra", "render-astra"):
            secret = sys.stdin.readline().rstrip("\r\n") if args.secret_stdin else os.environ.get("SUGINAMI_SITES_SERVICE_TOKEN")
            storage = Storage(secret)
            if args.action == "claim-astra":
                outcome = claim_astra(local, storage, args.plan_id, args.windows, args.mac)
            else:
                outcome = render_astra(local, storage, args.plan_id, args.agent_task, args.three)
        elif args.action == "gather":
            outcome = gather_plan(local, args.plan_id)
        elif args.action == "prepare":
            outcome = editorial_packet(local, args.plan_id, args.evidence)
        elif args.action == "render":
            if not args.producer.strip():
                raise ValueError("固有の制作セッションIDを指定してください")
            outcome = finish_candidate(local, args.plan_id, args.producer.strip(), args.font, args.voice_engine)
        elif args.action == "render-minutes":
            if not args.producer.strip():
                raise ValueError("固有の制作セッションIDを指定してください")
            outcome = minutes_candidate(local, args.plan_id, args.script, args.producer.strip(), args.font, args.voice_engine)
        elif args.action == "finish-v2":
            if not args.producer.strip():
                raise ValueError("固有の制作セッションIDを指定してください")
            with ledger(database) as db:
                selected_plan(db, args.plan_id)
                package = local / "editorial" / args.plan_id / "v2"
                if args.replace_ready:
                    outcome = stage_replacement(db, local, args.plan_id, args.producer.strip())
                else:
                    result = finish_v2(db, args.plan_id, package, production, args.producer.strip())
                    outcome = result | work_orders(db, production)
        else:
            with ledger(database) as db:
                if args.action == "review":
                    report = read_json(args.report)
                    if args.replace_ready:
                        result = approve_replacement(db, local, args.plan_id, args.replace_ready, report)
                    else:
                        result = review(db, args.plan_id, production, report)
                    outcome = result | work_orders(db, production)
                else:
                    outcome = work_orders(db, production)
        print(json.dumps(outcome, ensure_ascii=False, indent=2))
        expected = {"cloud-opus": "rendered", "claim-astra": "claimed", "render-astra": "rendered"}
        if args.action in expected and outcome.get("status") != expected[args.action]:
            cli.exit(2, "Cloud制作未完了。既存試行を照合し、自動再送しないでください。\n")
    except (OSError, ValueError, KeyError, ImportError, URLError, sqlite3.Error, subprocess.SubprocessError) as error:
        cli.exit(1, f"杉並区リールのCloud処理を続けられません。{error}\n")


if __name__ == "__main__":
    main()
