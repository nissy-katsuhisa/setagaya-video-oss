"""Read one saved Mac attempt. Never contact a producer or approve a retry."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from uuid import UUID

from instagram_cloud import HEX, PLAN, Storage, marker
from suginami_opus import OPUS

MAC_ATTEMPT = "mac-opus-attempt.json"


def key(plan):
    if not PLAN.fullmatch(plan):
        raise ValueError("計画IDを確認してください")
    return f"editorial/{plan}/v2/{MAC_ATTEMPT}"


def mac_attempt_present(local, store, plan):
    path = key(plan)
    try:
        (local / path).lstat()
        return True
    except FileNotFoundError:
        pass
    if path in marker(local).get("files", {}):
        return True
    remote, revision = store.state()
    if not revision or not remote or not isinstance(remote["files"], dict):
        raise ValueError("Mac試行の有無を照合できません")
    return path in remote["files"]


def inspect_attempt(store, plan, expected_job):
    path = key(plan)
    manifest, revision = store.state()
    info = manifest["files"][path]
    digest = info["sha256"]
    if (not HEX.fullmatch(digest) or info["chunks"] != [digest]
            or not 0 < info["size"] <= 65536):
        raise ValueError
    payload = store.blob(digest)
    if len(payload) != info["size"] or hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError
    record = json.loads(payload)
    job = record["job_id"]
    if (not isinstance(job, str) or str(UUID(job)) != job or job != expected_job
            or record["requested_model"] != OPUS or not HEX.fullmatch(record["input_sha256"])
            or record["status"] != "result_unknown" or record["output_received"] is not False):
        raise ValueError
    latest, current = store.state()
    if (not re.fullmatch(r'"[a-f0-9]{32}"', revision) or current != revision
            or latest["files"][path] != info):
        raise ValueError
    return {"status": "lookup_only", "plan_id": plan, "job_id": job,
            "revision": revision.strip('"'), "input_sha256": record["input_sha256"],
            "attempt_sha256": digest}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--secret-stdin", action="store_true", required=True)
    parser.add_argument("plan")
    parser.add_argument("--job-id", required=True)
    args = parser.parse_args()
    try:
        result = inspect_attempt(Storage(sys.stdin.readline().rstrip("\r\n")), args.plan, args.job_id)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        result = {"status": "unverified"}
    print(json.dumps({**result, "retry_allowed": False, "completed": False}))
    parser.exit(2)


if __name__ == "__main__":
    main()
