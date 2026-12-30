"""Resume rendering an existing Cloud Opus scene. Direct API generation is retired."""
from datetime import datetime

from instagram_cloud import LEDGER, PLAN, save
from instagram_ledger import JST, ledger
from instagram_production import require_unpublished, selected_plan, write_json
from instagram_planning import read_json
from suginami_opus import OPUS
from suginami_scene import render


HOST_FAILURES = ("unavailable", "connection_error", "transfer_unavailable")
ATTEMPT = "cloud-opus-attempt.json"
THREE_SHA256 = "76dea8151bc9352aef3528b4262e249b2604f62543828328db978d060d61a495"
INPUTS = ("evidence.json", "opus-brief.md", "narration-display.txt", "narration-reading.txt",
          "speech-timing.json", "mix.m4a")


def cloud_opus(local, store, plan_id, windows_reason, mac_reason, _three):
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
    if not attempt.is_file():
        return {"plan_id": plan_id, "status": "direct_api_disabled"}
    record = read_json(attempt)
    if record["status"] != "scene_completed":
        return {"plan_id": plan_id, "status": record["status"], "existing_attempt": True}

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
