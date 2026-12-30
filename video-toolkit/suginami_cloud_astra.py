"""Reserve and render a Codex-authored scene without calling a model API."""
from datetime import datetime
import json
import shutil
from uuid import uuid4

from instagram_cloud import LEDGER, PLAN, marker, save
from instagram_discord import notify_astra
from instagram_ledger import JST, ledger
from instagram_mac_status import mac_attempt_present
from instagram_production import plan_lock, read_json, require_unpublished, selected_plan, sha256, write_json
from suginami_cloud_opus import ATTEMPT as OPUS_ATTEMPT, HOST_FAILURES, INPUTS, THREE_SHA256
from suginami_minutes import evidence_sources
from suginami_reel_v2 import ASTRA, ASTRA_ATTEMPT, ASTRA_PROVENANCE, astra_task
from suginami_scene import render, renderer


OPTIONAL_INPUTS = ("approved-episode.json", "story-plan.json")


def current_package(local, plan):
    with ledger(local / LEDGER) as db:
        instruction = selected_plan(db, plan)
        require_unpublished(db, plan)
        status = db.execute("SELECT status FROM plans WHERE id=?", (plan,)).fetchone()[0]
    if (status != "production" or not instruction["topic_id"].startswith("minutes-")
            or instruction["planned_date"] != datetime.now(JST).date().isoformat()):
        raise ValueError("日本時間の当日の会議録方式の制作待ち計画を指定してください")
    return instruction


def input_hashes(package):
    names = INPUTS + tuple(name for name in OPTIONAL_INPUTS if (package / name).exists())
    if any(not (package / name).is_file() or (package / name).is_symlink() for name in names):
        raise ValueError("V2の制作資料を確認してください")
    return {name: sha256(package / name) for name in names}


def remote_files(store):
    state, revision = store.state()
    if not state or not revision or not isinstance(state.get("files"), dict):
        raise ValueError("共有台帳を確認できません")
    return state["files"]


def check_saved(local, store, path):
    state, revision = store.state()
    current = (state or {}).get("files", {}).get(path.relative_to(local).as_posix())
    if not revision or not current or current.get("sha256") != sha256(path):
        raise ValueError("Codex制作試行の共有記録と照合できません")
    return revision


def add_scene_library(package, three):
    scene = package / "scene"
    index = scene / "index.html"
    if (scene.is_symlink() or not index.is_file()
            or any(path.is_symlink() for path in scene.rglob("*"))):
        raise ValueError("Codexで作成したThree.jsシーンを確認してください")
    if not three.is_file() or sha256(three) != THREE_SHA256:
        raise ValueError("Three.jsの固定版を確認してください")
    library = scene / "three.module.js"
    if library.exists() and sha256(library) != THREE_SHA256:
        raise ValueError("シーン内のThree.jsが固定版と一致しません")
    if not library.exists():
        shutil.copyfile(three, library)


def claim_astra(local, store, plan, windows, mac):
    if not PLAN.fullmatch(plan) or {windows, mac} - set(HOST_FAILURES):
        raise ValueError("当日計画とWindows・Mac双方の接続結果を指定してください")
    package = local / "editorial" / plan / "v2"
    with plan_lock(package):
        instruction = current_package(local, plan)
        prefix = package.relative_to(local).as_posix() + "/"
        known = remote_files(store).keys() | marker(local).get("files", {}).keys()
        protected = {ASTRA_ATTEMPT, OPUS_ATTEMPT, ASTRA_PROVENANCE, "opus-model-provenance.json", "silent.mp4"}
        if (any((package / name).exists() for name in protected | {"scene"})
                or any(key.startswith(prefix) and
                       (key[len(prefix):] in protected or key.startswith(prefix + "scene/"))
                       for key in known)
                or mac_attempt_present(local, store, plan)):
            return {"status": "inspect_only", "plan_id": plan}
        hashes = input_hashes(package)
        if evidence_sources(read_json(package / "evidence.json")) != instruction["sources"]:
            raise ValueError("制作資料の出典が計画と一致しません")
        renderer()
        execution = uuid4().hex
        record = {"status": "claimed", "plan_id": plan, "execution_id": execution,
                  "requested_model": ASTRA, "agent_task": astra_task(execution),
                  "input_sha256": hashes, "windows": windows, "mac": mac,
                  "started_at": datetime.now(JST).isoformat()}
        attempt = package / ASTRA_ATTEMPT
        with attempt.open("x", encoding="utf-8") as file:
            json.dump(record, file, ensure_ascii=False, indent=2)
            file.write("\n")
        save(local, store)
        check_saved(local, store, attempt)
        try:
            notification = notify_astra(store, plan)["status"]
        except (OSError, ValueError, KeyError):
            notification = "pending"
        revision = check_saved(local, store, attempt)
        return {**record, "revision": revision, "notification": notification}


def render_astra(local, store, plan, agent_task, three):
    if not PLAN.fullmatch(plan):
        raise ValueError("計画IDを確認してください")
    package = local / "editorial" / plan / "v2"
    with plan_lock(package):
        current_package(local, plan)
        attempt = package / ASTRA_ATTEMPT
        check_saved(local, store, attempt)
        record = read_json(attempt)
        execution = record["execution_id"]
        if (record["plan_id"] != plan or record["requested_model"] != ASTRA
                or agent_task != record["agent_task"] or agent_task != astra_task(execution)
                or record["status"] not in ("claimed", "scene_completed", "rendered")):
            raise ValueError("確保済みのAstra制作担当を照合できません")
        if input_hashes(package) != record["input_sha256"]:
            raise ValueError("制作枠確保時の入力と一致しません")
        add_scene_library(package, three)
        provenance = package / ASTRA_PROVENANCE
        authorship = {"requested_model": ASTRA, "actual_models": [ASTRA], "plan_id": plan,
                      "execution": "codex-subagent", "execution_id": execution,
                      "agent_task": agent_task, "completed": True}
        video = package / "silent.mp4"
        if record["status"] == "claimed":
            if video.exists() or provenance.exists():
                raise ValueError("既存の映像またはモデル記録を確認してください")
            write_json(provenance, authorship)
            record["status"] = "scene_completed"
            write_json(attempt, record)
            save(local, store)
        elif read_json(provenance) != authorship:
            raise ValueError("保存済みのAstraモデル記録と一致しません")
        if record["status"] == "rendered":
            check_saved(local, store, video)
            return {"status": "rendered", "plan_id": plan, "model": ASTRA, "execution_id": execution}
        if not video.exists():
            render(package, read_json(package / "speech-timing.json")["frames"])
        record["status"] = "rendered"
        write_json(attempt, record)
        saved = save(local, store)
        return {"status": "rendered", "plan_id": plan, "model": ASTRA, "execution_id": execution,
                "revision": saved["revision"]}
