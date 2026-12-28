"""Claim and run the last-resort Anthropic API production route."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from uuid import uuid4
from suginami_usage import recover_usage

from instagram_cloud import LEDGER, PLAN, save
from instagram_discord import notify_cloud_opus, update_cloud_failure
from instagram_ledger import JST, ledger
from instagram_mac_status import mac_attempt_present
from instagram_planning import read_json
from instagram_production import require_unpublished, selected_plan, sha256, write_json
from suginami_minutes import evidence_sources
from suginami_opus import OPUS, cloud_executable, run
from suginami_scene import render, renderer


HOST_FAILURES = ("unavailable", "connection_error", "transfer_unavailable")
ATTEMPT = "cloud-opus-attempt.json"
THREE_SHA256 = "76dea8151bc9352aef3528b4262e249b2604f62543828328db978d060d61a495"
INPUTS = ("evidence.json", "opus-brief.md", "narration-display.txt", "narration-reading.txt",
          "speech-timing.json", "mix.m4a")


def generate_scene(package, three, diagnostics):
    # Share only the scene brief and its editorial inputs with the tool runner.
    with tempfile.TemporaryDirectory(prefix="opus-input-", dir=package.parents[3]) as temp:
        work = Path(temp)
        for name in INPUTS + ("approved-episode.json", "story-plan.json"):
            if (package / name).is_file():
                shutil.copyfile(package / name, work / name)
        shutil.copyfile(three, work / "three.module.js")
        run(work, cloud_api=True, diagnostics=diagnostics)
        provenance = work / "opus-model-provenance.json"
        summary = read_json(provenance)
        summary["execution_id"] = read_json(package / ATTEMPT)["execution_id"]
        write_json(provenance, summary)
        diagnostics["stage"] = "validate_scene"
        scene = work / "scene"
        if (scene.is_symlink() or not (scene / "index.html").is_file()
                or any(path.is_symlink() for path in scene.rglob("*"))):
            raise ValueError("Opusが作成したシーンのファイルを確認してください")
        diagnostics["stage"] = "commit_scene"
        shutil.copyfile(three, scene / "three.module.js")
        scene.replace(package / "scene")
        (work / "opus-model-provenance.json").replace(package / "opus-model-provenance.json")


def cloud_opus(local, store, plan_id, windows_reason, mac_reason, three):
    if not PLAN.fullmatch(plan_id) or {windows_reason, mac_reason} - set(HOST_FAILURES):
        raise ValueError("制作計画とWindows・Mac双方の接続結果を指定してください")
    with ledger(local / LEDGER) as db:
        instruction = selected_plan(db, plan_id)
        require_unpublished(db, plan_id)
        status = db.execute("SELECT status FROM plans WHERE id=?", (plan_id,)).fetchone()[0]
        if (status != "production" or not instruction["topic_id"].startswith("minutes-")
                or instruction["planned_date"] != datetime.now(JST).date().isoformat()):
            raise ValueError("日本時間の当日の会議録方式の制作待ち計画を指定してください")
    package = local / "editorial" / plan_id / "v2"
    attempt = package / ATTEMPT
    if attempt.exists():
        record = read_json(attempt)
        if record["status"] != "scene_completed":
            return {"plan_id": plan_id, "status": record["status"], "existing_attempt": True}
    else:
        if mac_attempt_present(local, store, plan_id):
            return {"plan_id": plan_id, "status": "mac_attempt_requires_lookup",
                    "existing_attempt": True, "retry_allowed": False}
        cloud_executable()
        renderer()
        if (not three.is_file() or sha256(three) != THREE_SHA256
                or any(not (package / name).is_file() for name in INPUTS)):
            raise ValueError("V2の制作資料と指定版のThree.jsを確認してください")
        if evidence_sources(read_json(package / "evidence.json")) != instruction["sources"]:
            raise ValueError("制作資料の出典が計画と一致しません")
        if any((package / name).exists() for name in ("scene", "silent.mp4", "opus-model-provenance.json")):
            raise ValueError("既存の映像または制作記録を先に確認してください")
        record = {"execution_id": uuid4().hex, "status": "started", "model": OPUS, "windows": windows_reason, "mac": mac_reason,
                  "started_at": datetime.now(JST).isoformat()}
        # This conditional save selects one executor before starting a paid API call.
        with attempt.open("x", encoding="utf-8") as file:
            json.dump(record, file, ensure_ascii=False, indent=2)
            file.write("\n")
        save(local, store)
        try:
            record["notification"] = notify_cloud_opus(store, plan_id)["status"]
        except (OSError, ValueError, KeyError):
            record["notification"] = "pending"
        diagnostics = {"stage": "prepare_inputs", "returncode": None}
        try:
            generate_scene(package, three, diagnostics)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            if isinstance(error, subprocess.TimeoutExpired):
                diagnostics["reason"] = "cli_timeout"
            elif isinstance(error, json.JSONDecodeError):
                diagnostics["reason"] = "malformed_json"
            usage = diagnostics.get("usage_record") or recover_usage(getattr(error, "stdout", None))
            receipt = {"plan_id": plan_id, "execution_id": record["execution_id"], "usage_record": usage}
            folder = package / "failed-usage"
            if folder.is_symlink():
                raise ValueError("費用の記録先を確認してください")
            folder.mkdir(exist_ok=True)
            with (folder / (record["execution_id"] + ".json")).open("x", encoding="utf-8") as file:
                json.dump(receipt, file)
            record.update(status="generation_failed", error=type(error).__name__,
                          diagnostics=diagnostics, failed_at=datetime.now(JST).isoformat())
        else:
            record["status"] = "scene_completed"
        write_json(attempt, record)
        save(local, store)
        if record["status"] != "scene_completed":
            update = update_cloud_failure(store, plan_id, record["execution_id"])
            return {"plan_id": plan_id, **record, "cost_update": update}

    provenance = read_json(package / "opus-model-provenance.json")
    if not (provenance.get("execution") == "cloud-anthropic-api"
            and provenance.get("completed") is True and provenance.get("actual_models") == [OPUS]):
        raise ValueError("CloudのOpus実応答モデルを確認できません")
    try:
        render(package, read_json(package / "speech-timing.json")["frames"])
    except (OSError, ValueError, RuntimeError) as error:
        return {"plan_id": plan_id, **record, "render_error": type(error).__name__}
    record["status"] = "rendered"
    write_json(attempt, record)
    saved = save(local, store)
    return {"plan_id": plan_id, **record, "revision": saved["revision"]}
