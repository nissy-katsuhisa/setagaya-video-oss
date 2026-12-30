"""Send reel completion and publication notifications to the existing Discord thread."""
from base64 import b64encode
from datetime import datetime
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

from instagram_ledger import JST
from suginami_reel_v2 import STYLE

AGENT = "DiscordBot (https://suginami-reels-insights.nissy-fortst.chatgpt.site, 1.0)"
THREAD = "1579034801950949436"
PARENT = "1523274715987443822"
GUILD = "1476627734791979143"
URL_PATH = re.compile(r"/api/v10/webhooks/\d{17,22}/[A-Za-z0-9_-]{20,150}\Z")
ACTION = "/api/loop/discord/"
MAX_VIDEO_BYTES = 20 * 1024 * 1024
SMALL_VIDEO_BYTES = 9_500_000
STANDALONE = re.compile(r"20\d{2}-\d{2}-\d{2}-[a-z0-9-]{1,80}\Z")
RELEASE_PREFIX = "publishing/standalone-publications/"
MEDIA_ID = re.compile(r"\d{12,24}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class NoDiscordRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def exchange_key():
    private = subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048"],
                             capture_output=True, check=True, timeout=20).stdout
    public = subprocess.run(["openssl", "pkey", "-pubout", "-outform", "DER"], input=private,
                            capture_output=True, check=True, timeout=10).stdout
    return private, b64encode(public).decode("ascii")


def open_envelope(private, ciphertext):
    if not re.fullmatch(r"[0-9a-f]{512}", ciphertext):
        raise ValueError("Discord設定の交換データが無効です")
    reader, writer = os.pipe()
    try:
        with os.fdopen(writer, "wb") as key:
            key.write(private)
        result = subprocess.run(
            ["openssl", "pkeyutl", "-decrypt", "-inkey", f"/dev/fd/{reader}", "-pkeyopt", "rsa_padding_mode:oaep",
             "-pkeyopt", "rsa_oaep_md:sha256", "-pkeyopt", "rsa_mgf1_md:sha256"],
            pass_fds=(reader,), input=bytes.fromhex(ciphertext), capture_output=True, check=True, timeout=10,
        )
    finally:
        os.close(reader)
    endpoint = result.stdout.decode("utf-8")
    parts = urlsplit(endpoint)
    if (parts.scheme != "https" or parts.netloc != "discord.com" or not URL_PATH.fullmatch(parts.path)
            or parts.query or parts.fragment):
        raise ValueError("Discord Webhookの送信先が無効です")
    return endpoint


def multipart_video(payload, video):
    if not re.fullmatch(r"[a-zA-Z0-9._-]+\.mp4", video.name) or video.stat().st_size > MAX_VIDEO_BYTES:
        raise ValueError("Discord添付用のMP4ファイル名またはサイズが無効です")
    boundary = uuid4().hex
    fields = payload | {"attachments": [{"id": 0, "filename": video.name}]}
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
        'Content-Type: application/json\r\n\r\n'
        + json.dumps(fields, ensure_ascii=False)
        + f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="files[0]"; filename="{video.name}"\r\n'
        'Content-Type: video/mp4\r\n\r\n'
    )
    return (f"multipart/form-data; boundary={boundary}",
            head.encode("utf-8") + video.read_bytes() + f"\r\n--{boundary}--\r\n".encode("ascii"))


def discord_request(url, *, payload=None, video=None, method=None):
    headers = {"User-Agent": AGENT, "Accept": "application/json"}
    data = None
    if video is not None:
        headers["Content-Type"], data = multipart_video(payload, video)
    elif payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode()
    request = Request(url, headers=headers, data=data, method=method)
    try:
        with build_opener(NoDiscordRedirect()).open(request, timeout=60 if video is not None else 20) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        if video is not None and error.code == 400:
            try:
                if json.load(error).get("code") == 40005:
                    return 413, None
            except (OSError, ValueError, AttributeError):
                pass
        return error.code, None
    except (OSError, URLError, ValueError):
        return None, None


def site_action(store, action, payload, *, optional=False):
    body, _ = store.request(ACTION + action, "POST", json.dumps(payload).encode(),
                            {"Content-Type": "application/json"}, optional=optional)
    return json.loads(body) if body is not None else {"status": "unavailable"}


def discord_connection(store):
    try:
        private, public = exchange_key()
        session = site_action(store, "session", {"public_key": public}, optional=True)
        if session["status"] != "pending_verification":
            return None, session
        if (session["parent"], session["guild"], session["thread"]) != (PARENT, GUILD, THREAD):
            raise ValueError("Discordの送信先設定が一致しません")
        url = open_envelope(private, session["ciphertext"])
    except (OSError, subprocess.SubprocessError, KeyError):
        raise ValueError("Discord設定をCloudで開けません") from None
    code, data = discord_request(url)
    if code != 200 or not isinstance(data, dict):
        return None, {"status": "verification_pending", "http_status": code}
    if data.get("type") != 1 or data.get("channel_id") != PARENT or data.get("guild_id", GUILD) != GUILD:
        return None, {"status": "wrong_webhook_channel"}
    return url, session


def playable_video(source, directory, *, limit=MAX_VIDEO_BYTES):
    if source.stat().st_size <= limit:
        return source

    from render import media_info

    seconds = float(media_info(source)["format"]["duration"])
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("視聴用MP4の尺を確認できません")
    bitrate = int(limit * 8 * 0.90 / seconds) - 64_000
    if bitrate < 64_000:
        raise ValueError("Discordの上限内では再生に必要なビットレートを確保できません")
    target = directory / source.name
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as staging:
        passlog = Path(staging) / "pass"
        common = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map", "0:v:0",
                  "-vf", "scale=720:1280:force_original_aspect_ratio=decrease:force_divisible_by=2",
                  "-threads", "2", "-c:v", "libx264", "-preset", "fast", "-b:v", str(bitrate),
                  "-pix_fmt", "yuv420p", "-passlogfile", str(passlog)]
        subprocess.run(common + ["-pass", "1", "-an", "-f", "null", "-"], check=True, timeout=180)
        draft = Path(staging) / target.name
        subprocess.run(common + ["-pass", "2", "-map", "0:a:0?", "-c:a", "aac", "-b:a", "64k",
                                 "-movflags", "+faststart", str(draft)], check=True, timeout=180)
        if draft.stat().st_size > limit:
            raise ValueError("圧縮した視聴用MP4がDiscordの添付上限を超えています")
        draft.replace(target)
    return target


def approved_attachment(store, manifest, plan_id, directory):
    from instagram_cloud import PLAN, materialize

    if not PLAN.fullmatch(plan_id) or not manifest:
        raise ValueError("通知対象の計画が無効です")
    item = next((row for row in manifest.get("discord_ready", []) if row.get("plan_id") == plan_id), {})
    key = f"publishing/experiments/{plan_id}/final.mp4"
    file = manifest.get("files", {}).get(key)
    if (item.get("production_style") != STYLE or not file
            or not item.get("video_sha256") or file.get("sha256") != item["video_sha256"]):
        raise ValueError("通知用の完成V2動画を共有台帳で確認できません")
    materialize(directory, {"files": {key: file}}, store)
    source = directory / (plan_id + ".mp4")
    (directory / key).replace(source)
    return playable_video(source, directory / "discord")


def post_video(url, payload, video):
    return discord_request(url + "?" + urlencode({"wait": "true", "thread_id": THREAD}),
                           payload=payload, video=video)


def delivered_video(code, message, video):
    return (code == 200 and isinstance(message, dict) and message.get("channel_id") == THREAD
            and re.fullmatch(r"\d{17,22}", message.get("id") or "")
            and any(item.get("filename") == video.name and item.get("size") == video.stat().st_size
                    for item in (message.get("attachments") or [])))


def send_attachment(url, payload, video, workspace):
    code, message = post_video(url, payload, video)
    if code == 413 and video.stat().st_size > SMALL_VIDEO_BYTES:
        original = workspace / video.name
        try:
            video = playable_video(original if original.is_file() else video,
                                   workspace / "smaller", limit=SMALL_VIDEO_BYTES)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return code, message, video
        code, message = post_video(url, payload, video)
    return code, message, video


def discord_size(text):
    return len(text.encode("utf-16-le")) // 2


def text_pages(text, limit):
    pages = []
    page, width = [], 0
    for character in text:
        size = 2 if ord(character) > 0xFFFF else 1
        if width + size > limit:
            pages.append("".join(page))
            page, width = [], 0
        page.append(character)
        width += size
    if page:
        pages.append("".join(page))
    return pages


def posting_message(item, *, cost=None):
    from instagram_ledger import time as ledger_time

    published_at = item.get("published_at")
    if published_at:
        timestamp = ledger_time(published_at).astimezone(JST).strftime("%Y-%m-%d %H:%M JST")
    elif item.get("planned_date"):
        timestamp = f"{item['planned_date']}（予定日・時刻未確定）"
    else:
        timestamp = "未確定"
    if item.get("caption_is_published"):
        label = "投稿文章"
        caption = item.get("caption") or "投稿文なし"
    else:
        label = "投稿文章（案）"
        caption = item.get("caption") or "未設定"
    if published_at:
        heading = "Instagram公開済み"
    elif item.get("review_pending"):
        heading = "動画完成（独立審査前）"
    else:
        heading = "動画完成（独立審査済み）"
    fields = f"**{label}**\n{caption}\n\n**仮説**\n{item.get('hypothesis') or '未記録'}\n\n**投稿日時**\n{timestamp}"
    if cost and discord_size(fields + "\n\n" + cost) <= 6000:
        fields += "\n\n" + cost
    body = f"**{heading}｜{item['title']}**\n\n{fields}"
    if discord_size(body) <= 2000:
        return {"content": body, "embeds": [], "allowed_mentions": {"parse": []}}
    if discord_size(fields) > 6000:
        raise ValueError("Discordの通知欄に収まらない投稿文章または仮説です")
    return {"content": f"**{heading}｜{item['title']}**", "allowed_mentions": {"parse": []},
            "embeds": [{"description": page} for page in text_pages(fields, 4000)]}


def delivery_record(store, plan_id):
    state, _ = store.state()
    return (state or {}).get("discord_deliveries", {}).get(plan_id, {})


def record_delivery(store, plan_id, field, *, old, new):
    from instagram_cloud import Conflict, PLAN

    for _ in range(3):
        state, revision = store.state()
        if not state:
            return False
        if STANDALONE.fullmatch(plan_id):
            filenames = ("published.json",) if field == "instagram_id" else ("creation.json", "scheduled.json")
            if not any(f"{RELEASE_PREFIX}{plan_id}/{filename}" in state["files"] for filename in filenames):
                return False
        elif field in ("cloud_opus", "codex_astra"):
            attempt = field.replace("_", "-") + "-attempt.json"
            if (not PLAN.fullmatch(plan_id)
                    or f"editorial/{plan_id}/v2/{attempt}" not in state["files"]):
                return False
        elif not any(item.get("plan_id") == plan_id for item in state.get("discord_ready", [])):
            return False
        deliveries = dict(state.get("discord_deliveries", {}))
        record = dict(deliveries.get(plan_id, {}))
        if record.get(field) != old:
            return False
        if new is None:
            record.pop(field, None)
        else:
            record[field] = new
        deliveries[plan_id] = record
        try:
            store.store_state(state | {"discord_deliveries": deliveries}, revision)
            return True
        except Conflict:
            continue
    raise Conflict("Discord送信記録が同時に更新されました")


def valid_message(code, message):
    return (code == 200 and isinstance(message, dict) and message.get("channel_id") == THREAD
            and re.fullmatch(r"\d{17,22}", message.get("id") or ""))


def send_posting_field(store, url, plan_id, field, payload):
    """Send a new Discord message once, reserving the receipt before the external write."""
    prior = delivery_record(store, plan_id).get(field)
    if prior:
        return prior
    reservation = {"status": "sending", "claim": uuid4().hex}
    if not record_delivery(store, plan_id, field, old=None, new=reservation):
        return delivery_record(store, plan_id).get(field, {"status": "pending"})
    code, message = discord_request(url + "?" + urlencode({"wait": "true", "thread_id": THREAD}),
                                    payload=payload)
    if valid_message(code, message):
        result = {"status": "sent", "message_id": message["id"]}
    elif code and 400 <= code < 500:
        result = None
    else:
        result = {"status": "delivery_uncertain"}
    record_delivery(store, plan_id, field, old=reservation, new=result)
    return result or {"status": "retry_pending", "http_status": code}


def notify_cloud_opus(store, plan_id):
    prior = delivery_record(store, plan_id).get("cloud_opus")
    if prior:
        return prior
    url, connection = discord_connection(store)
    if not url:
        return connection
    return send_posting_field(store, url, plan_id, "cloud_opus", {
        "content": f"**杉並リール｜Cloudで代替制作を開始**\n"
                   f"Windows・Macの制作経路が利用できないため、CloudのClaude Opus APIで制作します。\n計画 `{plan_id}`",
        "allowed_mentions": {"parse": []},
    })


def notify_astra(store, plan_id):
    prior = delivery_record(store, plan_id).get("codex_astra")
    if prior:
        return prior
    url, connection = discord_connection(store)
    if not url:
        return connection
    return send_posting_field(store, url, plan_id, "codex_astra", {
        "content": f"**杉並リール｜Codex Astraに切り替え**\n"
                   f"Windows・Macの制作経路が使えないため、GPT-6.3 Astraで制作します。\n計画 `{plan_id}`",
        "allowed_mentions": {"parse": []},
    })


def published_cost(store, plan_id):
    from suginami_usage import cost_line
    try:
        return cost_line(store, store.state()[0], plan_id)
    except (OSError, ValueError):
        return "Claude API利用額 不明（照合不能）"


def reserve_details(store, plan):
    reservation = {"status": "sending", "claim": uuid4().hex}
    if record_delivery(store, plan, "publication_details", old=None, new=reservation):
        return reservation
    return None


def reconcile_video_details(store, url, item, record):
    """A confirmed link may arrive before D1. Never post another message here."""
    from instagram_cloud import PLAN
    from instagram_ledger import time as parse_time

    plan = item["plan_id"]
    details = record.get("publication_details")
    video = record.get("video") or {}
    mid = video.get("message_id")
    link_id = record["instagram_id"].get("message_id")
    if details:
        return None if details.get("status") == "sent" else {"status": "publication_update_pending"}
    if (not PLAN.fullmatch(plan) or not mid or not link_id or mid == link_id
            or not all(re.fullmatch(r"\d{17,22}", str(i)) for i in (mid, link_id))
            or item.get("production_style") != STYLE or item.get("review_pending") is not False
            or item.get("caption_is_published") is not True or not item.get("caption")
            or not item.get("published_at") or not MEDIA_ID.fullmatch(item.get("instagram_post_id") or "")):
        return None
    day = parse_time(item["published_at"]).astimezone(JST).date()
    if (item.get("planned_date") != day.isoformat() or not plan.startswith(f"suginami-{day}-")
            or (datetime.now(JST).date() - day).days not in (0, 1)):
        return None
    pending = {"status": "publication_update_pending"}
    receipts = [r for r in store.receipts() if r.get("plan_id") == plan]
    if len(receipts) != 1 or receipts[0].get("media_id") != item["instagram_post_id"]:
        return pending

    def read(message_id):
        endpoint = f"{url}/messages/{message_id}?" + urlencode({"thread_id": THREAD})
        code, message = discord_request(endpoint, method="GET")
        if not valid_message(code, message) or message["id"] != message_id:
            return endpoint, None
        return endpoint, message

    _, link = read(link_id)
    if not link or link.get("content", "").strip().splitlines()[-1:] != [item["instagram_url"]]:
        return pending
    endpoint, message = read(mid)
    if not message or not message.get("attachments"):
        return pending
    cost = published_cost(store, plan)
    payload = posting_message(item, cost=cost)

    def matches(actual, expected):
        return all(actual.get(k) == expected[k] for k in ("content", "embeds"))

    sent = {"status": "sent", "message_id": mid}
    if matches(message, payload):
        return None if record_delivery(store, plan, "publication_details", old=None, new=sent) else pending
    draft = dict(item, published_at=None, caption_is_published=False)
    if (message.get("edited_timestamp") or video.get("instagram_post_id")
            or not any(matches(message, posting_message(dict(draft, review_pending=flag), cost=cost))
                       for flag in (True, False))):
        return pending
    reservation = reserve_details(store, plan)
    if not reservation:
        return pending
    code, updated = discord_request(endpoint, payload=payload, method="PATCH")
    if (valid_message(code, updated) and updated["id"] == mid and matches(updated, payload)
            and record_delivery(store, plan, "publication_details", old=reservation, new=sent)):
        return None
    return pending


def publication_messages(store, url, item):
    from instagram_d1 import reel_url

    if not reel_url(item.get("instagram_url")):
        return {"status": "publication_url_pending"}
    plan_id = item["plan_id"]
    post_id = item["instagram_post_id"]
    record = delivery_record(store, plan_id)
    id_receipt = record.get("instagram_id")
    if id_receipt:
        if id_receipt["status"] != "sent":
            return id_receipt
        try:
            return reconcile_video_details(store, url, item, record)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {"status": "publication_update_pending"}
    details = record.get("publication_details")
    if not details:
        video_message = record.get("video")
        if video_message:
            message_id = video_message["message_id"]
            reservation = None
            if video_message.get("instagram_post_id") == post_id:
                code, message = 200, {"id": message_id, "channel_id": THREAD}
            else:
                endpoint = f"{url}/messages/{message_id}?" + urlencode({"thread_id": THREAD})
                payload = posting_message(item, cost=published_cost(store, plan_id))
                reservation = reserve_details(store, plan_id)
                if not reservation:
                    return {"status": "publication_update_pending"}
                code, message = discord_request(endpoint, payload=payload, method="PATCH")
            if valid_message(code, message) and message["id"] == message_id:
                details = {"status": "sent", "message_id": message_id}
                if not record_delivery(store, plan_id, "publication_details", old=reservation, new=details):
                    return {"status": "publication_update_pending"}
            else:
                return {"status": "publication_update_pending", "http_status": code}
        if not details:
            details = send_posting_field(store, url, plan_id, "publication_details", posting_message(item))
    if details["status"] != "sent":
        return details
    return send_publication_link(store, url, plan_id, item.get("instagram_url"))


def send_publication_link(store, webhook, key, permalink):
    from instagram_d1 import reel_url

    if not reel_url(permalink):
        return {"status": "publication_url_pending"}
    return send_posting_field(store, webhook, key, "instagram_id",
                              {"content": f"**Instagram公開済み**\n{permalink}", "allowed_mentions": {"parse": []}})


def notify_published_plan(store, api, plan_id):
    """Use the confirmed Meta receipt immediately, independently of D1 ingestion."""
    receipt = next((row for row in store.receipts() if row.get("plan_id") == plan_id), None)
    media_id = (receipt or {}).get("media_id", "")
    if not MEDIA_ID.fullmatch(media_id):
        return {"status": "publication_receipt_pending"}
    row = api.graph(f"/{media_id}", "通知用の公開URLを照合", fields="id,permalink,media_product_type")
    if row.get("id") != media_id or row.get("media_product_type") != "REELS":
        return {"status": "publication_url_pending"}
    url, session = discord_connection(store)
    return send_publication_link(store, url, plan_id, row.get("permalink")) if url else session


def checked_blob(store, identifier):
    if not isinstance(identifier, str) or not DIGEST.fullmatch(identifier):
        raise ValueError("単発リールの保存ハッシュを確認できません")
    blob = store.blob(identifier)
    if sha256(blob).hexdigest() != identifier:
        raise ValueError("単発リールの保存内容が一致しません")
    return blob


def standalone_record(store, key, filename):
    state, _ = store.state()
    item = state["files"].get(f"{RELEASE_PREFIX}{key}/{filename}")
    return json.loads(checked_blob(store, item["sha256"])) if item else None


def standalone_video(store, key):
    creation = standalone_record(store, key, "creation.json")
    if creation:
        caption = checked_blob(store, creation["caption_sha256"]).decode()
        chunks = creation["video_chunks"]
        checksum = creation["video_sha256"]
        if creation["key"] != key or creation["jst_date"] != key[:10]:
            raise ValueError("制作完了通知の単発枠が一致しません")
        metadata = creation
    else:
        marker = standalone_record(store, key, "scheduled.json") or {}
        release = json.loads(checked_blob(store, marker["release_sha256"]))
        spec, approval = release["spec"], release["approval"]
        if (spec["key"] != key or spec["jst_date"] != marker["jst_date"]
                or spec["username"] != "marumie_suginamikugikai" or spec["video_sha256"] != approval["video_sha256"]
                or spec["caption_sha256"] != approval["caption_sha256"]
                or any(approval.get("checks", {}).get(name) is not True
                       for name in ("question_notice", "official_minutes", "playback", "caption_sources", "rights"))):
            raise ValueError("単発リールの審査対象と予約が一致しません")
        caption = checked_blob(store, spec["caption_sha256"]).decode()
        chunks = release["video_chunks"]
        checksum = spec["video_sha256"]
        metadata = spec
    video = b"".join(checked_blob(store, part) for part in chunks)
    if not 0 < len(video) <= MAX_VIDEO_BYTES or sha256(video).hexdigest() != checksum:
        raise ValueError("単発リールの動画が保存済みファイルと一致しません")
    title = metadata.get("title") or caption.splitlines()[0]
    review = "（独立審査前）" if creation else ""
    planned_time = metadata.get("jst_time", "18:00")
    payload = {"content": f"**動画完成{review}｜{title}**\n投稿予定 {metadata['jst_date']} {planned_time} JST",
               "allowed_mentions": {"parse": []}}
    return payload, video


def standalone_publication(store, webhook, key):
    receipt = standalone_record(store, key, "published.json") or {}
    if receipt.get("status") != "published" or not MEDIA_ID.fullmatch(receipt.get("media_id") or ""):
        return {"status": "publication_receipt_pending"}
    return send_publication_link(store, webhook, key, receipt.get("url"))


def notify_standalone(store, key, *, published):
    """Notify from owner-only standalone files and their publication receipt."""
    if not STANDALONE.fullmatch(key):
        raise ValueError("単発リールのキーを確認できません")
    field = "instagram_id" if published else "standalone_video"
    prior = delivery_record(store, key).get(field)
    if prior:
        return prior
    if published:
        webhook, session = discord_connection(store)
        return standalone_publication(store, webhook, key) if webhook else session

    payload, video = standalone_video(store, key)
    webhook, session = discord_connection(store)
    if not webhook:
        return session
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        source = directory / (key + ".mp4")
        source.write_bytes(video)
        claim = {"status": "sending", "claim": uuid4().hex}
        if not record_delivery(store, key, field, old=None, new=claim):
            return delivery_record(store, key).get(field, {"status": "pending"})
        code, message, attachment = send_attachment(webhook, payload, source, directory)
        if delivered_video(code, message, attachment):
            result = {"status": "sent", "message_id": message["id"]}
        elif code and 400 <= code < 500:
            result = None
        else:
            result = {"status": "delivery_uncertain"}
        record_delivery(store, key, field, old=claim, new=result)
        return result or {"status": "retry_pending", "http_status": code}


def notify_discord(store, *, verify_only=False):
    url, session = discord_connection(store)
    if url is None:
        return session
    revision = session["revision"]
    verified = site_action(store, "verified", {"revision": revision})
    if verify_only:
        return {"status": verified["status"], "deliveries": []}
    sent = []
    waiting = verified.get("waiting", [])
    manifest = store.state()[0] or {}
    items = {item["plan_id"]: item for item in manifest.get("discord_ready", [])}
    video_pending = set()
    today = datetime.now(JST).date().isoformat()
    for plan in waiting:
        item = items.get(plan, {})
        planned_date = item.get("planned_date")
        if item.get("production_style") != STYLE or not isinstance(planned_date, str) or planned_date < today:
            continue
        from suginami_usage import cost_line
        payload = posting_message(item, cost=cost_line(store, manifest, plan))
        with tempfile.TemporaryDirectory() as tmp:
            try:
                video = approved_attachment(store, manifest, plan, Path(tmp))
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                sent.append({"plan_id": plan, "status": "video_pending"})
                video_pending.add(plan)
                continue
            claim = site_action(store, "claim", {"revision": revision, "plan_id": plan})
            if claim["status"] != "claimed":
                continue
            code, message, video = send_attachment(url, payload, video, Path(tmp))
            receipt = {"plan_id": plan, "claim": claim["claim"], "status": "delivery_uncertain"}
            if delivered_video(code, message, video):
                receipt.update(status="sent", channel_id=THREAD, message_id=message["id"])
            elif code and 400 <= code < 500:
                receipt["status"] = "retry_pending"
            completed = site_action(store, "finish", receipt)
            sent.append({"plan_id": plan, "http_status": code, **completed})
            if completed["status"] == "sent":
                record_delivery(store, plan, "video", old=None,
                                new={"message_id": completed["message_id"],
                                     "instagram_post_id": item.get("instagram_post_id")})
            else:
                video_pending.add(plan)
            if code == 429:
                return {"status": verified["status"], "deliveries": sent}
    publications = []
    for item in (store.state()[0] or {}).get("discord_ready", []):
        post_id = item.get("instagram_post_id")
        if (item["plan_id"] in video_pending or not item.get("published_at")
                or not isinstance(post_id, str) or not re.fullmatch(r"\d{1,22}", post_id)):
            continue
        result = publication_messages(store, url, item)
        if result:
            publications.append({"plan_id": item["plan_id"], **result})
            if result.get("http_status") == 429:
                return {"status": verified["status"], "deliveries": sent, "publication_ids": publications}
    latest = store.state()[0] or {}
    for key, delivered in latest.get("discord_deliveries", {}).items():
        if (STANDALONE.fullmatch(key) and delivered.get("standalone_video") and not delivered.get("instagram_id")
                and f"{RELEASE_PREFIX}{key}/published.json" in latest["files"]):
            result = standalone_publication(store, url, key)
            publications.append({"release_key": key, **result})
            if result.get("http_status") == 429:
                break
    return {"status": verified["status"], "deliveries": sent, "publication_ids": publications}


def update_cloud_failure(store, plan_id, execution_id):
    """Only the executor that just saved a failure may edit its existing notice."""
    from suginami_usage import failed_history, failed_cost
    from instagram_cloud import PLAN

    try:
        if not PLAN.fullmatch(plan_id):
            return "pending"
        manifest, _ = store.state()
        notice = manifest.get("discord_deliveries", {}).get(plan_id, {}).get("cloud_opus", {})
        mid = notice.get("message_id")
        if notice.get("status") != "sent" or not re.fullmatch(r"\d{17,22}", mid or ""):
            return "pending"
        receipts = failed_history(store, manifest, plan_id)
        if not any(r["execution_id"] == execution_id for r in receipts):
            return "pending"
        url, _ = discord_connection(store)
        if not url:
            return "pending"
        endpoint = f"{url}/messages/{mid}?" + urlencode({"thread_id": THREAD})
        body = f"**杉並リール｜Cloud制作未完了**\n計画 `{plan_id}`\n{failed_cost(receipts)}"
        code, msg = discord_request(endpoint, payload={"content": body, "allowed_mentions": {"parse": []}},
                                    method="PATCH")
        if valid_message(code, msg) and msg["id"] == mid:
            return "updated"
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, subprocess.SubprocessError):
        pass
    return "pending"
