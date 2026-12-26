"""Publish one independently reviewed Suginami Reel in its planned JST slot."""
import argparse
from contextlib import closing, contextmanager
from datetime import date, datetime, time
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener
from uuid import uuid4
from zoneinfo import ZoneInfo

from instagram_cloud import LEDGER, PLAN, NoRedirect, Storage, materialize, normalized_receipt
from instagram_d1 import ACCOUNT, reel_url
from instagram_production import approved_video_plan, posting_caption
from instagram_video import MAX_UPLOAD_BYTES
from suginami_reel_v2 import STYLE, approved_v2
from suginami_quality import changed_quality_keys, quality_passes


GRAPH = "https://graph.facebook.com/v27.0"
APP_ID = "1490833966526597"
ACCOUNT_ID = "17841411978455490"
JST = ZoneInfo("Asia/Tokyo")
SLOT = time(18)
ATTEMPTS = "publishing/instagram-api/"
ATTEMPT_NAME = re.compile(r"(\d{4}-\d{2}-\d{2})_(suginami-\d{4}-\d{2}-\d{2}-[12])\.json\Z")
MEDIA_FIELDS = "id,caption,media_product_type,permalink,timestamp"
IDENTIFIER = re.compile(r"[0-9]{12,24}\Z")


class CheckpointError(ValueError):
    pass


class MetaError(ValueError):
    def __init__(self, message, kind="invalid_response", **numbers):
        super().__init__(message)
        self.details = {"kind": kind, **{k: v for k, v in numbers.items() if type(v) is int}}


class Instagram:
    def __init__(self, token):
        if not token:
            raise MetaError("INSTAGRAM_PUBLISH_ACCESS_TOKEN が設定されていません")
        self.token = token
        self.opener = build_opener(NoRedirect())

    def request(self, url, operation, data=None, headers=None, scheme="Bearer"):
        request = Request(url, data=data, headers={"Authorization": scheme + " " + self.token, **(headers or {})})
        try:
            with self.opener.open(request, timeout=60) as reply:
                result = json.load(reply)
        except HTTPError as error:
            try:
                detail = json.load(error).get("error", {})
                code, subcode = detail.get("code"), detail.get("error_subcode")
            except (ValueError, AttributeError, OSError):
                code = subcode = None
            raise MetaError(f"{operation}: HTTP {error.code}" +
                            (f" / Graph {code}" if type(code) is int else "") +
                            (f" / subcode {subcode}" if type(subcode) is int else ""),
                            "http", http=error.code, graph=code, subcode=subcode) from None
        except (ValueError, OSError) as error:
            raise MetaError(f"{operation}: Metaの応答を確認できません（{type(error).__name__}）", "transport" if isinstance(error, OSError) else "decode") from None
        if not isinstance(result, dict) or result.get("error"):
            raise MetaError(f"{operation}: Metaの正常応答を確認できません")
        return result

    def graph(self, path, operation, fields=None, body=None, query=None):
        params = {**(query or {}), **({"fields": fields} if fields else {})}
        url = GRAPH + path + ("?" + urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        return self.request(url, operation, data, {"Content-Type": "application/json"} if data else None)

    def rows(self, path, operation, fields=None):
        query = {"limit": 100}
        seen = set()
        while True:
            result = self.graph(path, operation, fields=fields, query=query)
            if not isinstance(result.get("data"), list):
                raise MetaError(f"{operation}: 一覧を確認できません")
            yield from result["data"]
            paging = result.get("paging") or {}
            if not paging.get("next"):
                return
            cursor = (paging.get("cursors") or {}).get("after")
            if not cursor or cursor in seen:
                raise MetaError(f"{operation}: 一覧の続きが確認できません")
            seen.add(cursor)
            query["after"] = cursor

    def check(self):
        app = self.graph("/app", "アプリ照合", fields="id").get("id")
        accounts = list(self.rows("/me/assigned_instagram_accounts", "対象アカウント照合", "id,username"))
        permissions = list(self.rows("/me/permissions", "投稿権限照合"))
        if app != APP_ID or sum(x.get("id") == ACCOUNT_ID and x.get("username") == ACCOUNT for x in accounts) != 1:
            raise MetaError("アプリと投稿先の組み合わせを確認できません")
        if not any(x.get("permission") == "instagram_content_publish" and x.get("status") == "granted"
                   for x in permissions):
            raise MetaError("instagram_content_publish が付与されていません")
        rows = self.graph(f"/{ACCOUNT_ID}/content_publishing_limit", "投稿上限照合",
                          fields="quota_usage,config").get("data") or []
        if len(rows) != 1:
            raise MetaError("投稿上限を確認できません")
        usage, limit = rows[0].get("quota_usage"), (rows[0].get("config") or {}).get("quota_total")
        if type(usage) is not int or type(limit) is not int:
            raise MetaError("投稿上限を確認できません")
        return usage < limit

    def prepare(self, caption, video, attempt):
        result = self.graph(f"/{ACCOUNT_ID}/media", "非公開コンテナ作成", body={
            "media_type": "REELS", "upload_type": "resumable", "caption": caption, "is_ai_generated": True,
        })
        container = result.get("id") or ""
        if not isinstance(container, str) or not IDENTIFIER.fullmatch(container):
            raise MetaError("コンテナIDが不正です")
        attempt.save("container_created", container_id=container)
        attempt.stage = "upload"
        url = urlsplit(result.get("uri") or "")
        if not (url.scheme == "https" and url.netloc == "rupload.facebook.com"
                and re.fullmatch(rf"/ig-api-upload/(?:v[0-9]+\.[0-9]+/)?{container}", url.path)
                and not url.query and not url.fragment):
            raise MetaError("Metaのアップロード先を確認できません")
        result = self.request(url.geturl(), "動画アップロード", video, {
            "Content-Type": "application/octet-stream", "offset": "0", "file_size": str(len(video)),
        }, scheme="OAuth")
        if result.get("success") is not True:
            raise MetaError("動画アップロードの完了を確認できません")
        return container

    def wait_until_ready(self, container):
        for check in range(6):
            if check:
                sleep(30)
            status = self.graph(f"/{container}", "動画の準備状況", fields="status_code").get("status_code")
            if status == "FINISHED":
                return
            if status != "IN_PROGRESS":
                reason = status if status in ("ERROR", "EXPIRED", "PUBLISHED") else "UNRECOGNIZED"
                raise MetaError(f"動画の準備状況: {reason}", reason)
        raise MetaError("動画の準備状況: IN_PROGRESS (poll limit)", "poll_limit")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def extract(store, manifest, root, names):
    materialize(root, {"files": {name: manifest["files"][name] for name in names}}, store)


def candidate(store, manifest, root, day, *, v2_only=False, blocked=None):
    extract(store, manifest, root, [LEDGER])
    with closing(sqlite3.connect((root / LEDGER).as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = list(db.execute("""
            SELECT p.id, p.status, p.title, p.sources_json, p.artifact_json, p.review_json, x.post_id
            FROM plans p JOIN experiments e ON e.id = p.experiment_id
            LEFT JOIN experiment_posts x ON x.plan_id = p.id
            WHERE e.account_username = ? AND p.planned_date = ?
        """, (ACCOUNT, day.isoformat())))
    if len(rows) > 1:
        raise ValueError("同じ日付に複数の投稿計画があります")
    if not rows or rows[0]["status"] != "ready" or rows[0]["post_id"] is not None:
        return None
    row = rows[0]
    artifact, review = (json.loads(row[field] or "{}") for field in ("artifact_json", "review_json"))
    if v2_only and artifact.get("production_style") != STYLE:
        return None
    plan = row["id"]
    if not PLAN.fullmatch(plan):
        raise ValueError("投稿計画IDが無効です")
    prefix = f"publishing/experiments/{plan}"
    names = [f"{prefix}/{name}" for name in ("publication-handoff.json", "video-plan.json", "final.mp4")]
    if manifest["files"].get(names[-1], {}).get("size", 0) > MAX_UPLOAD_BYTES:
        raise ValueError("審査済みMP4がアップロード確認済みの容量を超えています。再制作と再審査が必要です")
    extract(store, manifest, root, names)
    folder = root / prefix
    handoff = json.loads((root / names[0]).read_text(encoding="utf-8"))
    approved = approved_video_plan(folder, artifact)
    if v2_only and not approved_v2(artifact, approved):
        return None
    if artifact.get("production_style") == STYLE:
        changes = changed_quality_keys(approved, day)
        if changes:
            if blocked is not None:
                blocked.update(status="quality_criteria_updated", day=day.isoformat(),
                               plan_id=plan, changed_keys=changes)
            return None
    if "quality_criteria" in approved and not quality_passes(approved, review):
        raise ValueError("完成版の品質審査が合格していません")
    caption = posting_caption(approved, row["title"], json.loads(row["sources_json"]), artifact.get("credits", ""))
    video = (root / names[-1]).read_bytes()
    sha = digest(video)
    checks = review.get("checks") or {}
    if not (caption and 0 < len(caption.strip()) <= 2200 and handoff.get("caption") == caption
            and handoff.get("plan_id") == plan and handoff.get("planned_date") == day.isoformat()
            and handoff.get("path") == artifact.get("video") == "final.mp4"
            and handoff.get("sha256") == artifact.get("video_sha256") == review.get("video_sha256") == sha
            and artifact.get("plan_sha256") == review.get("plan_sha256")
            and all(checks.get(key) is True for key in ("official_facts", "treatment", "playback"))
            and video and len(video) <= MAX_UPLOAD_BYTES):
        raise ValueError("審査記録と投稿文・MP4が一致しません")
    return plan, caption.strip(), video


class Attempt:
    """Keep the original claim key and advance only our own ETag. Never retry Meta."""
    def __init__(self, store, manifest, revision, record):
        self.store, self.manifest, self.revision = store, manifest, revision
        self.record = record
        self.key = f"{ATTEMPTS}{record['day']}_{record['plan_id']}.json"
        self.save("create", certainty="publish_not_sent")

    def save(self, stage, **changes):
        self.stage = stage
        record = self.record | changes | {"stage": stage, "updated": datetime.now(JST).isoformat()}
        # Retain a returned ID for one best-effort failure checkpoint, using the same ETag.
        self.record = record
        data = json.dumps(record, ensure_ascii=False).encode()
        sha = digest(data)
        index = self.manifest["files"] | {self.key: {"size": len(data), "sha256": sha, "chunks": [sha]}}
        latest = self.manifest | {"files": index}
        self.store.ensure_blob(sha, data)
        revision = self.store.store_state(latest, self.revision)
        if not revision:
            raise ValueError("台帳の版が不明です")
        self.manifest, self.revision, self.record = latest, revision, record

    @contextmanager
    def guard(self):
        try:
            yield
        except Exception as exc:
            details = exc.details if isinstance(exc, MetaError) else {"kind": "local_or_storage"}
            try:
                self.save(self.stage, failure=details)
            except Exception:
                raise CheckpointError(f"{self.stage}: 証跡保存未確認・再送禁止") from None
            if isinstance(exc, MetaError):
                raise
            raise CheckpointError(f"{self.stage}: 処理未確認・再送禁止") from None


def capture_attempt(store, manifest, revision, day, plan, caption, video):
    record = {"attempt_id": uuid4().hex, "plan_id": plan, "day": day.isoformat(),
              "caption_sha256": digest(caption.encode()), "video_sha256": digest(video)}
    return Attempt(store, manifest, revision, record)


def awaiting_reconciliation(store, manifest, receipts):
    for name, meta in manifest["files"].items():
        if not name.startswith(ATTEMPTS):
            continue
        match = ATTEMPT_NAME.fullmatch(name[len(ATTEMPTS):])
        if not match or match[2] in receipts:
            continue
        data = store.blob(meta["sha256"])
        if digest(data) != meta["sha256"]:
            raise ValueError("投稿実行記録とハッシュが一致しません")
        record = json.loads(data)
        if (record["day"], record["plan_id"]) != (match[1], match[2]):
            raise ValueError("投稿実行記録の計画日または計画IDが一致しません")
        yield record


def matching_reel(rows, caption_hash, day):
    matches = []
    for row in rows:
        if digest((row.get("caption") or "").strip().encode()) != caption_hash:
            continue
        if not row.get("media_product_type") or not row.get("timestamp"):
            raise MetaError("同じ投稿文を検出しましたが、投稿種別や公開日時を照合できません")
        if row["media_product_type"] != "REELS":
            continue
        published = datetime.fromisoformat(row["timestamp"])
        if published.tzinfo is None:
            raise MetaError("同じ投稿文を検出しましたが、公開日時のタイムゾーンを照合できません")
        if published.astimezone(JST).date() != day:
            continue
        if not reel_url(row.get("permalink")) or not IDENTIFIER.fullmatch(row.get("id") or ""):
            raise MetaError("同じ投稿文を検出しましたが、公開URLや投稿IDを照合できません")
        matches.append(row)
    if len(matches) > 1:
        raise ValueError("同じ投稿文の公開結果が複数見つかりました")
    return matches[0] if matches else None


def day_has_reel(rows, day):
    for row in rows:
        if row.get("media_product_type") != "REELS":
            continue
        try:
            published = datetime.fromisoformat(row.get("timestamp") or "")
        except ValueError:
            raise MetaError("公開一覧のリールの公開日時を照合できません") from None
        if published.tzinfo is None:
            raise MetaError("公開一覧のリールの公開日時のタイムゾーンを照合できません")
        if published.astimezone(JST).date() == day:
            return True
    return False


def record_publication(store, plan, row):
    store.publication(normalized_receipt(plan, media_id=row["id"]))
    return {"status": "published", "plan_id": plan, "media_id": row["id"], "url": row["permalink"]}


def publish_today(api, store, now, first_day, *, v2_only=False):
    day = now.date()
    if day < first_day or now.time() < SLOT:
        raise ValueError("登録された公開日時の範囲外です")
    manifest, revision = store.state()
    if manifest is None:
        raise ValueError("共有台帳が未初期化です")
    receipts = {record["plan_id"] for record in store.receipts()}
    blocked = {}
    with tempfile.TemporaryDirectory() as directory:
        target = candidate(store, manifest, Path(directory), day, v2_only=v2_only, blocked=blocked)
    pending = list(awaiting_reconciliation(store, manifest, receipts))
    if not (target or pending):
        return blocked or {"status": "no_reviewed_reel", "day": day.isoformat()}

    has_quota = api.check()
    rows = list(api.rows(f"/{ACCOUNT_ID}/media", "公開一覧照合", MEDIA_FIELDS))
    reconciled = []
    for item in pending:
        found = matching_reel(rows, item["caption_sha256"], date.fromisoformat(item["day"]))
        if found and item.get("media_id") and found["id"] != item["media_id"]:
            raise MetaError("試行記録と公開一覧の投稿IDが一致しません")
        if found:
            record_publication(store, item["plan_id"], found)
            receipts.add(item["plan_id"])
            reconciled.append(item["plan_id"])

    if not target:
        return {"status": "reconciliation_checked", **({"blocked": blocked} if blocked else {}),
                "confirmed": len(reconciled), "pending": len(pending) - len(reconciled), "day": day.isoformat()}
    plan, caption, video = target
    if plan in receipts:
        return {"status": "already_published", "plan_id": plan}
    found = matching_reel(rows, digest(caption.encode()), day)
    if found:
        return record_publication(store, plan, found)
    if any(name.startswith(f"{ATTEMPTS}{day.isoformat()}_") for name in manifest["files"]):
        return {"status": "awaiting_reconciliation", "plan_id": plan}
    if day_has_reel(rows, day):
        return {"status": "daily_slot_used", "day": day.isoformat()}
    if not has_quota:
        raise MetaError("Metaの投稿上限に達しています")

    attempt = capture_attempt(store, manifest, revision, day, plan, caption, video)
    with attempt.guard():
        return send_once(api, store, attempt, day, plan, caption, video)


def send_once(api, store, attempt, day, plan, caption, video):
    container = api.prepare(caption, video, attempt)
    attempt.stage = "processing"
    api.wait_until_ready(container)
    attempt.stage = "preflight"
    if datetime.now(JST).date() != day:
        raise ValueError("準備完了時点で公開予定日を過ぎています")
    rows = list(api.rows(f"/{ACCOUNT_ID}/media", "公開直前の重複照合", MEDIA_FIELDS))
    found = matching_reel(rows, digest(caption.encode()), day)
    if found:
        return record_publication(store, plan, found)
    if day_has_reel(rows, day):
        return {"status": "daily_slot_used", "day": day.isoformat()}
    attempt.save("publish", certainty="unknown")
    if datetime.now(JST).date() != day:
        raise ValueError("公開予定日を過ぎています")
    result = api.graph(f"/{ACCOUNT_ID}/media_publish", "リール公開", body={"creation_id": container})
    media_id = result.get("id") or ""
    if not isinstance(media_id, str) or not IDENTIFIER.fullmatch(media_id):
        attempt.save("publish", failure={"kind": "missing_media_id"})
        return {"status": "awaiting_reconciliation", "plan_id": plan}
    attempt.save("verify", media_id=media_id)
    failure = {"kind": "unmatched"}
    for check in range(3):
        if check:
            sleep(3)
        try:
            row = api.graph(f"/{media_id}", "公開済みリールの確認", fields=MEDIA_FIELDS)
        except MetaError as exc:
            failure = exc.details
            continue
        if row.get("id") == media_id and matching_reel([row], digest(caption.encode()), day):
            attempt.stage = "receipt"
            attempt.record = attempt.record | {"certainty": "media_verified"}
            publication = record_publication(store, plan, row)
            try:
                labeled = api.graph(f"/{media_id}", "AI情報ラベルの照会",
                                    fields="is_ai_generated").get("is_ai_generated")
            except MetaError:
                labeled = None
            return publication | {"ai_info": labeled if type(labeled) is bool else "unverified"}
    attempt.save("verify", failure=failure)
    return {"status": "awaiting_reconciliation", "plan_id": plan, "media_id": media_id}


def publishing_result(result):
    # Publishing v2 only accepts its existing ig_finish statuses. The R2 receipt
    # and attempt lists were checked. A hold never means a confirmed publication.
    if result["status"] == "quality_criteria_updated":
        return {"status": "reconciliation_checked", "day": result["day"],
                "plan_id": result["plan_id"], "blocked": result}
    if "blocked" in result:
        return {**result, "plan_id": result["blocked"]["plan_id"]}
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--from-date", type=date.fromisoformat, help="このJST日付以降の計画を公開")
    cli.add_argument("--v2-only", action="store_true", help="V2の制作記録を検証できる承認済み動画だけ公開")
    args = cli.parse_args()
    try:
        api = Instagram(os.environ.get("INSTAGRAM_PUBLISH_ACCESS_TOKEN"))
        if args.from_date is None:
            result = {"meta": "verified", "quota_available": api.check()}
        else:
            store = Storage(sys.stdin.readline().rstrip("\r\n"))
            result = publish_today(api, store, datetime.now(JST), args.from_date, v2_only=args.v2_only)
            if result["status"] in {"published", "already_published"}:
                from instagram_discord import notify_published_plan

                try:
                    delivery = notify_published_plan(store, api, result["plan_id"])
                    result["discord"] = {"status": delivery["status"]}
                except (OSError, ValueError, KeyError, URLError):
                    result["discord"] = {"status": "pending"}
        print(json.dumps(publishing_result(result) if args.from_date is not None else result, ensure_ascii=False), flush=True)
    except (ValueError, OSError, URLError, sqlite3.Error, KeyError) as error:
        if not isinstance(error, (MetaError, CheckpointError)):
            error = type(error).__name__
        cli.exit(1, f"杉並リールのAPI投稿を確認できません。{error}\n")


if __name__ == "__main__":
    main()
