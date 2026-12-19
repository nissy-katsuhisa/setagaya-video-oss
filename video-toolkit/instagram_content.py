"""Join verified descriptions of finished reels to measurements by Instagram ID."""

from datetime import timedelta
from hashlib import sha256
import json
import math

from instagram_d1 import ACCOUNT
from instagram_ledger import LIMIT, checkpoints, iso


def validate_content_profile(profile, duration):
    if not isinstance(profile, dict):
        raise ValueError("完成動画の内容を content_profile に記録してください")
    content = {}
    for key in ("audience", "opening_line", "takeaway"):
        value = profile.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"完成動画の content_profile.{key} を記録してください")
        content[key] = value.strip()
    answer = profile.get("answer_at_s")
    if (type(answer) not in (int, float)
            or type(duration) not in (int, float) or not math.isfinite(duration)
            or not 0 <= answer < duration):
        raise ValueError("完成動画で答えの要点が最初に伝わる秒数を記録してください")
    return content | {"answer_at_s": answer}


def published_profiles(db, publishing):
    from instagram_production import approved_video_plan

    profiles = {}
    for row in db.execute("""
        SELECT p.platform_post_id, plan.id, plan.artifact_json
        FROM experiment_posts link JOIN posts p ON p.id = link.post_id
        JOIN plans plan ON plan.id = link.plan_id
        WHERE p.account_username=? AND p.platform='instagram' AND plan.status='ready'
          AND plan.artifact_json IS NOT NULL
    """, (ACCOUNT,)):
        try:
            artifact = json.loads(row["artifact_json"])
            plan = approved_video_plan(publishing / "experiments" / row["id"], artifact)
            profile = validate_content_profile(plan.get("content_profile"), plan.get("duration_seconds"))
            title = plan["title"].strip()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if title:
            profiles[row["platform_post_id"]] = {"title": title, "content": profile}

    for path in sorted((publishing / "standalone-publications").glob("*/content-profile.json")):
        try:
            raw = path.with_name("published.json").read_bytes()
            receipt = json.loads(raw)
            recorded = json.loads(path.read_bytes())
            media_id = receipt.get("media_id")
            if (receipt.get("status") != "published" or not isinstance(media_id, str) or not media_id.isdecimal()
                    or recorded["media_id"] != media_id or recorded["receipt_sha256"] != sha256(raw).hexdigest()
                    or (receipt.get("video_sha256") and receipt["video_sha256"] != recorded.get("video_sha256"))):
                continue
            profile = validate_content_profile(recorded.get("content_profile"), recorded.get("duration_seconds"))
            title = recorded["title"].strip()
            if title:
                profiles.setdefault(media_id, {"title": title, "content": profile})
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    return profiles


def content_examples(db, now, publishing, metric, source):
    if publishing is None:
        return []
    profiles = published_profiles(db, publishing)
    if not profiles:
        return []
    since = now - timedelta(days=60)
    measurements = {
        item["media_id"]: item["metrics"][metric]
        for item in checkpoints(db, now, since=since).values()
        if item["source"] == source and item["media_id"] in profiles
    }
    rows = db.execute("""
        SELECT platform_post_id, published_at
        FROM posts WHERE platform='instagram' AND account_username=?
          AND julianday(published_at) BETWEEN julianday(?) AND julianday(?)
        ORDER BY julianday(published_at) DESC, platform_post_id DESC
    """, (ACCOUNT, iso(since), iso(now)))
    examples = []
    for row in rows:
        media_id = row["platform_post_id"]
        if media_id not in profiles:
            continue
        examples.append({"media_id": media_id, "published_at": row["published_at"],
                         **profiles[media_id], "checkpoints": measurements.get(media_id, {})})
        if len(examples) == LIMIT:
            break
    return examples
