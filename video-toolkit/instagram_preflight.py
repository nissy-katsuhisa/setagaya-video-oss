"""Read-only check of today's private V2 handoff. Never acquires a publishing slot."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys
import tempfile

from instagram_cloud import HEX, LEDGER, Storage
from instagram_production import read_json, review_passes, selected_plan
from instagram_publish import ATTEMPTS, JST, candidate, digest


def inspect_slot(store, day, expected_plan=None, expected_hash=None):
    manifest, revision = store.state()
    if not manifest or not revision:
        return {"status": "unverified"}
    result = {"day": day.isoformat(), "revision": revision}
    blocked = {}
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        target = candidate(store, manifest, root, day, v2_only=True, blocked=blocked)
        if not target and not blocked:
            result["status"] = "not_ready"
        else:
            plan = target[0] if target else blocked["plan_id"]
            folder = root / "publishing/experiments" / plan
            applied = read_json(folder / "video-plan.json")
            handoff = read_json(folder / "publication-handoff.json")
            with closing(sqlite3.connect((root / LEDGER).as_uri() + "?mode=ro", uri=True)) as db:
                db.row_factory = sqlite3.Row
                row = db.execute("SELECT artifact_json,review_json FROM plans WHERE id=?", (plan,)).fetchone()
                artifact, report = (json.loads(value) for value in row)
                instruction = selected_plan(db, plan)
            hashes = {k: digest((folder / name).read_bytes()) for k, name in (
                ("plan", "video-plan.json"), ("video", "final.mp4"), ("handoff", "publication-handoff.json"))}
            hashes["caption"] = digest(handoff["caption"].strip().encode())
            fingerprint = digest(json.dumps(hashes, sort_keys=True).encode())
            result.update(plan_id=plan, hashes=hashes, fingerprint=fingerprint)
            if (plan not in (f"suginami-{day}-1", f"suginami-{day}-2")
                    or (expected_plan is not None and expected_plan != plan)
                    or applied.get("instagram_experiment") != instruction
                    or handoff.get("plan_id") != plan or handoff.get("planned_date") != day.isoformat()):
                result["status"] = "plan_mismatch"
            elif (artifact.get("video") != "final.mp4" or artifact.get("plan") != "video-plan.json"
                  or handoff.get("path") != "final.mp4" or handoff.get("sha256") != hashes["video"]
                  or handoff["caption"] != applied.get("post_caption")
                  or (expected_hash is not None and fingerprint != expected_hash)
                  or any(hashes[k] != d.get(k + "_sha256") for k in ("plan", "video") for d in (artifact, report))):
                result["status"] = "hash_mismatch"
            elif blocked:
                result.update(blocked)
            elif not review_passes(artifact, folder, report):
                result["status"] = "review_failed"
            else:
                result["status"] = "reviewed"
    result["attempt"] = any(k.startswith(f"{ATTEMPTS}{day}_") for k in manifest["files"])
    result["receipt"] = any(r["plan_id"].startswith(f"suginami-{day}-") for r in store.receipts())
    if revision != store.state()[1]:
        return {"status": "state_changed", "day": day.isoformat()}
    if result["status"] == "reviewed" and (result["attempt"] or result["receipt"]):
        result["status"] = "inspect_only"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secret-stdin", action="store_true", required=True)
    parser.add_argument("--plan-id")
    parser.add_argument("--fingerprint")
    args = parser.parse_args()
    day = datetime.now(JST).date()
    try:
        if args.fingerprint is not None and not HEX.fullmatch(args.fingerprint):
            raise ValueError()
        result = inspect_slot(Storage(sys.stdin.readline().rstrip("\r\n")), day, args.plan_id, args.fingerprint)
        if day != datetime.now(JST).date():
            result = {"status": "day_changed"}
    except Exception:
        result = {"status": "unverified"}
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] == "reviewed" else 2


if __name__ == "__main__":
    sys.exit(main())
