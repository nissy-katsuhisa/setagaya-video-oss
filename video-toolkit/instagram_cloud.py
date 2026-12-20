"""Persist the Instagram ledger and production files in the existing private Site."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import sys
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from instagram_d1 import ACCOUNT, reel_url
from instagram_sites import cards
from instagram_production import approved_video_plan, posting_caption, write_json
from instagram_reference import intake_report, reference_key
from instagram_treatment import CAPTION_NAMES
from suginami_reel_v2 import STYLE, approved_v2

ORIGIN = "https://suginami-reels-insights.nissy-fortst.chatgpt.site"
ROOTS = ("publishing", "editorial", "collection", "reel-analysis", "assets")
LEDGER = "publishing/social.sqlite3"
CHUNK = 4 * 1024 * 1024
STAMP = ".instagram-cloud.json"
HEX = re.compile(r"[0-9a-f]{64}\Z")
PLAN = re.compile(r"suginami-\d{4}-\d{2}-\d{2}-[12]\Z")


class Conflict(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Storage:
    def __init__(self, secret):
        if not secret:
            raise ValueError("既存Sitesのサービス認証を設定してください")
        self.headers = {"OAI-Sites-Authorization": "Bearer " + secret}
        self.opener = build_opener(NoRedirect())

    def request(self, route, method="GET", body=None, headers=None, optional=False):
        request = Request(ORIGIN + route, method=method, data=body,
                          headers=self.headers | (headers or {}))
        try:
            with self.opener.open(request, timeout=75) as response:
                return response.read(), response.headers
        except HTTPError as error:
            if error.code == 404 and optional:
                return None, {}
            if error.code in (409, 412):
                raise Conflict(f"Sitesに先行する更新があります（HTTP {error.code}）") from None
            raise ValueError(f"Sitesが HTTP {error.code} を返しました（{method} {route.split('?')[0]}）") from None

    def state(self):
        body, headers = self.request("/api/loop/state", optional=True)
        if body is None:
            return None, None
        manifest = json.loads(body)
        if manifest.get("version") != 1 or LEDGER not in manifest.get("files", {}):
            raise ValueError("Sitesの台帳マニフェストが無効です")
        if not headers.get("ETag"):
            raise ValueError("Sitesから台帳の版が返りませんでした")
        return manifest, headers["ETag"]

    def store_state(self, manifest, revision):
        options = {"If-Match": revision} if revision else {"If-None-Match": "*"}
        body = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        try:
            _, headers = self.request("/api/loop/state", "PUT", body, options | {"Content-Type": "application/json"})
        except (Conflict, URLError, TimeoutError):
            latest, etag = self.state()
            if latest == manifest:
                return etag
            raise
        if not headers.get("ETag"):
            raise ValueError("Sitesから更新後の台帳の版が返りませんでした")
        return headers["ETag"]

    def ensure_blob(self, digest, data):
        body, _ = self.request("/api/loop/blobs/" + digest, "HEAD", optional=True)
        if body is None:
            self.request("/api/loop/blobs/" + digest, "PUT", data, {"Content-Type": "application/octet-stream"})

    def blob(self, digest):
        return self.request("/api/loop/blobs/" + digest)[0]

    def receipts(self):
        cursor = None
        while True:
            suffix = "?" + urlencode({"cursor": cursor}) if cursor else ""
            page = json.loads(self.request("/api/loop/publications" + suffix)[0])
            yield from page["items"]
            cursor = page["cursor"]
            if not cursor:
                break

    def dashboard(self):
        return json.loads(self.request("/hypotheses.json")[0])

    def notify_discord(self):
        from instagram_discord import notify_discord

        return notify_discord(self)

    def publication(self, receipt):
        path = "/api/loop/publications/" + receipt["plan_id"]
        body = json.dumps(receipt).encode()
        return json.loads(self.request(path, "PUT", body, {"Content-Type": "application/json"})[0])


@contextmanager
def locked(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".instagram-cloud.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def checked_path(value):
    path = PurePosixPath(value)
    if (len(path.parts) < 2 or path.parts[0] not in ROOTS or str(path) != value or "\\" in value
            or any(part.startswith(".") for part in path.parts)):
        raise ValueError("復元対象のファイルパスが無効です")
    return path


def sqlite_copy(source, target):
    with sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True) as original:
        with sqlite3.connect(target) as backup:
            original.backup(backup)
            check = backup.execute("PRAGMA quick_check").fetchone()[0]
            if check != "ok":
                raise ValueError("SQLite台帳の整合性を確認できません")


def files(root):
    for name in ROOTS:
        tree = root / name
        if tree.is_symlink():
            raise ValueError("共有対象のフォルダーにはシンボリックリンクを使用できません")
        for path in sorted(tree.rglob("*")):
            relative = path.relative_to(root)
            if any(part.startswith(".") for part in relative.parts) or path.name.endswith(("-journal", "-wal", "-shm")):
                continue
            if path.is_symlink():
                raise ValueError(f"共有対象のファイルにシンボリックリンクがあります（{relative}）")
            if path.is_file():
                yield relative.as_posix(), path


def describe(path, upload=None):
    full = hashlib.sha256()
    size, hashes = 0, []
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK), b""):
            digest = hashlib.sha256(chunk).hexdigest()
            hashes.append(digest)
            full.update(chunk)
            size += len(chunk)
            if upload:
                upload(digest, chunk)
    return {"size": size, "sha256": full.hexdigest(), "chunks": hashes}


def marker(root):
    path = root / STAMP
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def discord_ready(db, root, indexed):
    values = {"white": "白", "yellow": "黄", "cyan": "水色", "top": "上", "bottom": "下"}
    query = """SELECT p.id, p.title, p.planned_date, p.sources_json, p.artifact_json, p.status,
                      e.change_json, e.hypothesis, post.platform_post_id AS instagram_post_id,
                      post.published_at, post.permalink, post.title AS published_caption
               FROM plans p JOIN experiments e ON e.id=p.experiment_id
               LEFT JOIN experiment_posts x ON x.plan_id=p.id
               LEFT JOIN posts post ON post.id=x.post_id
               WHERE p.artifact_json IS NOT NULL AND e.account_username=?
                 AND (p.status='review' OR (p.status='ready' AND p.review_json IS NOT NULL))
               ORDER BY p.planned_date,p.slot"""
    notifications = []
    for row in db.execute(query, (ACCOUNT,)):
        if not PLAN.fullmatch(row["id"]):
            continue
        artifact = json.loads(row["artifact_json"]) if row["artifact_json"] else {}
        folder = root / "publishing" / "experiments" / row["id"]
        approved = approved_video_plan(folder, artifact)
        title = approved.get("title", "").strip() or row["title"]
        summary = " ".join(scene["narration_text"].strip() for scene in approved.get("scenes", [])
                           if scene.get("kind") == "explanation" and scene.get("narration_text"))
        sources = json.loads(row["sources_json"])
        confirmed_caption = row["published_caption"] is not None and row["published_at"] is not None
        caption = row["published_caption"] if confirmed_caption else posting_caption(
            approved, title, sources, artifact.get("credits", ""))
        change = json.loads(row["change_json"])
        before, after = (values.get(change[key], change[key]) for key in ("from", "to"))
        label = change.get("label") or CAPTION_NAMES.get(change["variable"], change["variable"])
        notice = {"plan_id": row["id"], "title": title, "summary": summary[:1000],
                  "planned_date": row["planned_date"], "sources": sources,
                  "change": f"{label} {before} → {after}",
                  "caption": caption, "caption_is_published": confirmed_caption, "hypothesis": row["hypothesis"],
                  "published_at": row["published_at"], "instagram_post_id": row["instagram_post_id"],
                  "instagram_url": row["permalink"], "review_pending": row["status"] == "review"}
        video = indexed.get(f"publishing/experiments/{row['id']}/final.mp4")
        if (approved_v2(artifact, approved) and video and artifact.get("video") == "final.mp4"
                and artifact.get("video_sha256") == video["sha256"]):
            notice.update(production_style=STYLE, video_sha256=video["sha256"])
        notifications.append(notice)
    return notifications


def save(root, store, *, initialize=False):
    with locked(root), tempfile.TemporaryDirectory() as tmp:
        local = marker(root)
        remote, revision = store.state()
        same_files = remote is not None and local.get("files") == remote["files"]
        if (revision != local.get("revision") and not same_files) or (revision is None and not initialize):
            raise Conflict("共有状態の版が異なります。既存の作業を保全し、共有状態から再開してください")
        snapshot = Path(tmp) / "ledger.sqlite3"
        sqlite_copy((root / LEDGER), snapshot)
        known = {chunk for data in (remote or {}).get("files", {}).values() for chunk in data["chunks"]}

        def upload(digest, chunk):
            if digest not in known:
                store.ensure_blob(digest, chunk)
                known.add(digest)

        indexed = {key: describe(snapshot if key == LEDGER else path, upload) for key, path in files(root)}
        with sqlite3.connect(snapshot) as db:
            db.row_factory = sqlite3.Row
            hypotheses = cards(db)
            ready = discord_ready(db, root, indexed)
        manifest = {"version": 1, "files": indexed, "hypotheses": hypotheses}
        if ready:
            manifest["discord_ready"] = ready
        if remote and remote.get("discord_deliveries"):
            manifest["discord_deliveries"] = remote["discord_deliveries"]
        if manifest != remote:
            revision = store.store_state(manifest, revision)
        write_json(root / STAMP, {"revision": revision, "files": indexed})
        displayed = store.dashboard()["hypotheses"]
        if any(next((card for card in displayed if card.get("id") == item["id"]), None) != item for item in hypotheses):
            raise ValueError("Sitesのグリッドから保存した検証結果を読み戻せませんでした")
        state, actual = store.state()
        if actual != revision or state != manifest:
            raise Conflict("台帳の保存後に共有状態が更新されました。最新版から再開してください")
        result = {"revision": revision, "files": len(indexed), "cards": len(displayed), "changed": manifest != remote}
        standalone_notices = any(item.get("standalone_video") for item in manifest.get("discord_deliveries", {}).values())
        if ready or standalone_notices:
            try:
                result["discord"] = store.notify_discord()
            except (OSError, ValueError, URLError) as error:
                result["discord"] = {"status": "pending", "reason": str(error)}
            latest, latest_revision = store.state()
            if latest and latest["files"] == indexed and latest_revision != revision:
                write_json(root / STAMP, {"revision": latest_revision, "files": indexed})
                result["revision"] = latest_revision
        return result


def materialize(stage, remote, store):
    for key, info in remote["files"].items():
        name = checked_path(key)
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            for digest in info["chunks"]:
                if not HEX.fullmatch(digest):
                    raise ValueError("共有状態のハッシュが無効です")
                chunk = store.blob(digest)
                if hashlib.sha256(chunk).hexdigest() != digest:
                    raise ValueError(f"共有ファイルの破損を検出しました（{key}）")
                out.write(chunk)
        if describe(target) != info:
            raise ValueError(f"共有ファイルがマニフェストと一致しません（{key}）")


def add_reference(store, value, *, video_digest=None, now=None):
    received_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    report = intake_report(value, received_at, video_digest=video_digest)
    key = f"reel-analysis/{reference_key(report['url'])}/analysis.json"
    payload = (json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    if len(payload) > CHUNK:
        raise ValueError("動画本体や詳細な文字起こしを除き、場面と観察内容をまとめてください")
    digest = hashlib.sha256(payload).hexdigest()
    info = {"sha256": digest, "size": len(payload), "chunks": [digest]}
    manifest, revision = store.state()
    if manifest is None:
        raise ValueError("共有台帳が未初期化です")
    previous = manifest["files"].get(key)
    if previous:
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            root = Path(folder)
            materialize(root, {"files": {key: previous}}, store)
            old = json.loads((root / key).read_text(encoding="utf-8"))
        if (old | {"received_at": received_at}) == report:
            return {"status": "already_registered", "path": key, "revision": revision}

    store.ensure_blob(digest, payload)
    for attempt in range(3):
        latest = manifest | {"files": manifest["files"] | {key: info}}
        try:
            revision = store.store_state(latest, revision)
            break
        except Conflict:
            manifest, revision = store.state()
            if attempt == 2 or manifest is None or manifest["files"].get(key) != previous:
                raise
    saved, confirmed = store.state()
    if saved["files"].get(key) != info or store.blob(digest) != payload:
        raise Conflict("参考分析の保存版を読み戻せませんでした")
    return {"status": "registered", "path": key, "revision": confirmed,
            "duration_s": report["structure"]["duration_s"], "beats": len(report["structure"]["beats"])}


def restore(root, store):
    with locked(root), tempfile.TemporaryDirectory(dir=root) as tmp:
        remote, revision = store.state()
        if remote is None:
            raise ValueError("共有台帳が未初期化です。確認済みの元台帳を初回保存してください")
        previous = marker(root)
        current = dict(files(root))
        if previous.get("revision") == revision and current.keys() == remote["files"].keys():
            return {"revision": revision, "files": len(current), "restored": False}
        if current:
            expected = previous.get("files", {})
            if current.keys() != expected.keys():
                raise Conflict("未保存のローカル作業があります。別の新しい作業領域で復元してください")
            # SQLite's online backup provides a stable, verified copy even with a journal.
            if LEDGER in current:
                snapshot = Path(tmp) / "compare.sqlite3"
                sqlite_copy(current[LEDGER], snapshot)
                current[LEDGER] = snapshot
            if any(describe(path) != expected[key] for key, path in current.items()):
                raise Conflict("未保存のローカル変更があります。別の新しい作業領域で復元してください")
        stage = Path(tmp) / "stage"
        materialize(stage, remote, store)
        with sqlite3.connect((stage / LEDGER).as_uri() + "?mode=ro", uri=True) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("復元した台帳の整合性を確認できません")
        for key in current.keys() - remote["files"].keys():
            (root / checked_path(key)).unlink()
        for key in remote["files"]:
            name = checked_path(key)
            destination = root / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            (stage / name).replace(destination)
        write_json(root / STAMP, {"revision": revision, "files": remote["files"]})
        return {"revision": revision, "files": len(remote["files"]), "restored": True}


def normalized_receipt(plan, media_id=None, permalink=None):
    if not PLAN.fullmatch(plan) or bool(media_id) == bool(permalink):
        raise ValueError("計画IDと、メディアIDまたは公開URLを1つ指定してください")
    if media_id and not (media_id.isascii() and media_id.isdecimal()):
        raise ValueError("InstagramメディアIDは数字で指定してください")
    if permalink and not reel_url(permalink):
        raise ValueError("Instagramの公開リールURLを指定してください")
    value = {"media_id": media_id} if media_id else {"permalink": permalink}
    return {"plan_id": plan, **value}


def local_receipts(root, store):
    folder = root / "publishing" / "instagram-publications"
    count = 0
    for receipt in store.receipts():
        item = normalized_receipt(receipt["plan_id"], receipt.get("media_id"), receipt.get("permalink"))
        path = folder / (item["plan_id"] + ".json")
        if path.is_file() and json.loads(path.read_text(encoding="utf-8")) != item:
            raise Conflict(f"公開結果の紐づけが競合しました（{item['plan_id']}）")
        if not path.exists():
            write_json(path, item)
        count += 1
    return {"receipts": count}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--local", type=Path, default=Path("local"))
    cli.add_argument("--secret-stdin", action="store_true")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("restore")
    commands.add_parser("receipts")
    discord = commands.add_parser("discord", help="Discordに完成動画または公開リンクを通知")
    action = discord.add_mutually_exclusive_group()
    action.add_argument("--verify-only", action="store_true")
    action.add_argument("--standalone-created", metavar="RELEASE_KEY")
    action.add_argument("--standalone-published", metavar="RELEASE_KEY")
    saved = commands.add_parser("save")
    saved.add_argument("--initialize", action="store_true")
    reference = commands.add_parser("reference-add", help="確認した参考動画の分析結果を非公開ライブラリに登録")
    reference.add_argument("analysis", type=Path)
    reference.add_argument("--video", type=Path, help="URLのない添付動画の識別に使うローカルファイル")
    posted = commands.add_parser("publication")
    posted.add_argument("plan_id")
    keys = posted.add_mutually_exclusive_group(required=True)
    keys.add_argument("--media-id")
    keys.add_argument("--permalink")
    args = cli.parse_args()
    try:
        secret = sys.stdin.readline().rstrip("\r\n") if args.secret_stdin else os.environ.get("SUGINAMI_SITES_SERVICE_TOKEN")
        store = Storage(secret)
        if args.command == "restore":
            result = restore(args.local.resolve(), store)
        elif args.command == "save":
            result = save(args.local.resolve(), store, initialize=args.initialize)
        elif args.command == "receipts":
            result = local_receipts(args.local.resolve(), store)
        elif args.command == "reference-add":
            digest = None
            if args.video:
                with args.video.open("rb") as video:
                    digest = hashlib.file_digest(video, "sha256").hexdigest()
            result = add_reference(store, json.loads(args.analysis.read_text(encoding="utf-8-sig")),
                                   video_digest=digest)
        elif args.command == "discord":
            from instagram_discord import notify_discord, notify_standalone

            if args.standalone_created or args.standalone_published:
                result = notify_standalone(store, args.standalone_created or args.standalone_published,
                                           published=bool(args.standalone_published))
            else:
                result = notify_discord(store, verify_only=args.verify_only)
        else:
            result = store.publication(normalized_receipt(args.plan_id, args.media_id, args.permalink))
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, KeyError, URLError, sqlite3.Error) as error:
        cli.exit(1, f"Cloud共有処理を続けられません。{error}\n")


if __name__ == "__main__":
    main()
