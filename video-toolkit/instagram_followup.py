"""Update the existing ledger, dashboard, and Discord after a confirmed Reel."""
import argparse
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit

# The repository root contains legacy CLI wrappers named editorial.py and render.py.
# -I excludes the working directory and PYTHONPATH. Import only sibling toolkit modules.
_toolkit = str(Path(__file__).resolve().parent)
if Path(_toolkit).name == "video-toolkit" and sys.path[:1] != [_toolkit]:
    sys.path.insert(0, _toolkit)

from instagram_cloud import LEDGER, PLAN, Storage, restore, save
from instagram_d1 import ACCOUNT, D1, observations, reel_url
from instagram_discord import notify_discord
from instagram_ledger import bind, ledger, sync
from instagram_publish import JST

OPS_SHA256 = "76d584b2a842af45b938c7c974e289771aba344c2b9169764113555e71c2d013"
ID = re.compile(r"[0-9]{12,24}\Z")


def finished_reel(store, day, plan_id):
    manifest, _ = store.state()
    if not manifest:
        raise ValueError("共有台帳が未初期化です")
    ready = {
        item["plan_id"]: item for item in manifest.get("discord_ready", [])
        if item.get("planned_date") == day.isoformat() and not item.get("review_pending")
        and PLAN.fullmatch(item.get("plan_id") or "")
        and (plan_id is None or item["plan_id"] == plan_id)
    }
    receipts = [row for row in store.receipts()
                if row.get("plan_id") in ready and ID.fullmatch(row.get("media_id") or "")]
    if len(receipts) > 1:
        raise ValueError("当日の公開記録が複数あるため、対象を一意に確認できません")
    if not receipts:
        return None
    receipt = receipts[0]
    item = ready[receipt["plan_id"]]
    delivery = (manifest.get("discord_deliveries", {}).get(receipt["plan_id"], {}).get("instagram_id") or {})
    return receipt, item, delivery.get("status") == "sent"


def production_row(d1, media_id):
    if not ID.fullmatch(media_id):
        raise ValueError("メディアIDを照合できません")
    rows = d1.query(f"""
        SELECT DISTINCT c.permalink, c.published_at,
            (SELECT MAX(i.observed_at) FROM instagram_reel_insights i
             WHERE i.username = '{ACCOUNT}' AND i.media_id = c.media_id) AS observed_at
        FROM instagram_content c JOIN accounts a ON a.id = c.account_id
        WHERE LOWER(LTRIM(a.username, '@')) = '{ACCOUNT}'
          AND CAST(c.media_id AS TEXT) = '{media_id}' AND c.product_type IN ('REELS', 'REEL')
          AND c.published_at IS NOT NULL
    """)
    if len(rows) > 1:
        raise ValueError("本番D1の公開記録を一意に確認できません")
    return rows[0] if rows else None


def instant(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("計測または公開日時のタイムゾーンが確認できません")
    return result


def dashboard_matches(store, row):
    data = json.loads(store.request("/data.json")[0])
    wanted_path = urlsplit(row["permalink"]).path.rstrip("/")
    post = next((p for p in data.get("posts", []) if urlsplit(p.get("url") or "").path.rstrip("/") == wanted_path), None)
    if not post:
        return False
    if not row.get("observed_at"):
        return True
    return bool(post.get("observedAt") and instant(post["observedAt"]) >= instant(row["observed_at"]))


def sync_dashboard(store, work):
    source = store.request("/suginami-ops.py")[0]
    if sha256(source).hexdigest() != OPS_SHA256:
        raise ValueError("既存ダッシュボード更新スクリプトのSHA-256が一致しません")
    path = work / "suginami_ops.py"
    path.write_bytes(source)
    spec = spec_from_file_location("suginami_ops", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.sync_dashboard(store)


def run(store, day, plan_id=None, retry=False):
    confirmed = finished_reel(store, day, plan_id)
    if confirmed is None and retry and plan_id is None:
        day -= timedelta(days=1)
        confirmed = finished_reel(store, day, None)
    if confirmed is None:
        return {"status": "no_confirmed_publication"}
    receipt, item, sent = confirmed
    media_id = receipt["media_id"]
    plan = receipt["plan_id"]
    d1 = D1(argparse.Namespace(d1_api=True, wrangler_database=None, wrangler_config=None))
    row = production_row(d1, media_id)
    if not row:
        return {"status": "waiting_for_d1_publication", "plan_id": plan, "media_id": media_id}
    if not reel_url(row.get("permalink")) or instant(row["published_at"]).astimezone(JST).date() != day:
        raise ValueError("D1の公開URLまたは公開日が投稿枠に一致しません")

    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        if not (item.get("caption_is_published") and item.get("instagram_post_id") == media_id):
            local = work / "local"
            restore(local, store)
            with ledger(local / LEDGER) as db:
                sync(db, observations(d1))
                bind(db, plan, media_id, datetime.now(timezone.utc))
            save(local, store)
        elif not sent:
            notify_discord(store)
        if not dashboard_matches(store, row):
            sync_dashboard(store, work)
        reflected = dashboard_matches(store, row)
    latest, _ = store.state()
    id_receipt = latest.get("discord_deliveries", {}).get(plan, {}).get("instagram_id") or {}
    return {"status": "publication_confirmed", "plan_id": plan, "media_id": media_id,
            "dashboard_reflected": reflected, "measured": bool(row.get("observed_at")),
            "discord_notified": id_receipt.get("status") == "sent"}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--plan-id")
    cli.add_argument("--retry", action="store_true", help="当日の公開記録に加え、前日の遅延分を確認")
    args = cli.parse_args()
    try:
        now = datetime.now(JST)
        if now.time() < time(18):
            raise ValueError("公開枠より前の実行です")
        outcome = run(Storage(sys.stdin.readline().rstrip("\r\n")), now.date(), args.plan_id, args.retry)
        print(json.dumps(outcome, ensure_ascii=False))
    except (KeyError, ValueError, OSError) as error:
        cli.exit(1, f"公開後の照合を続けられません。{error}\n")
