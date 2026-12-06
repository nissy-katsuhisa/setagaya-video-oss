"""Send reviewed reel notifications to the fixed Discord thread from Codex Cloud."""
from base64 import b64encode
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

AGENT = "DiscordBot (https://suginami-reels-insights.nissy-fortst.chatgpt.site, 1.0)"
THREAD = "1579034801950949436"
PARENT = "1523274715987443822"
GUILD = "1476627734791979143"
URL_PATH = re.compile(r"/api/v10/webhooks/\d{17,22}/[A-Za-z0-9_-]{20,150}\Z")
ACTION = "/api/loop/discord/"
MAX_VIDEO_BYTES = 20 * 1024 * 1024
SMALL_VIDEO_BYTES = 9_500_000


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
    if not file or file.get("sha256") != item.get("video_sha256") or not item.get("video_sha256"):
        raise ValueError("審査済みMP4を共有台帳で確認できません")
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


def posting_message(item):
    from instagram_ledger import JST, time as ledger_time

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
    heading = "Instagram公開済み" if published_at else "動画完成（独立審査済み）"
    fields = f"**{label}**\n{caption}\n\n**仮説**\n{item.get('hypothesis') or '未記録'}\n\n**投稿日時**\n{timestamp}"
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
    from instagram_cloud import Conflict

    for _ in range(3):
        state, revision = store.state()
        if not state or not any(item.get("plan_id") == plan_id for item in state.get("discord_ready", [])):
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


def publication_messages(store, url, item):
    plan_id = item["plan_id"]
    post_id = item["instagram_post_id"]
    record = delivery_record(store, plan_id)
    id_receipt = record.get("instagram_id")
    if id_receipt:
        return id_receipt if id_receipt["status"] != "sent" else None
    details = record.get("publication_details")
    if not details:
        video_message = record.get("video")
        if video_message:
            message_id = video_message["message_id"]
            if video_message.get("instagram_post_id") == post_id:
                code, message = 200, {"id": message_id, "channel_id": THREAD}
            else:
                endpoint = f"{url}/messages/{message_id}?" + urlencode({"thread_id": THREAD})
                code, message = discord_request(endpoint, payload=posting_message(item), method="PATCH")
            if valid_message(code, message) and message["id"] == message_id:
                details = {"status": "sent", "message_id": message_id}
                if not record_delivery(store, plan_id, "publication_details", old=None, new=details):
                    details = delivery_record(store, plan_id).get("publication_details")
            elif code != 404:
                return {"status": "publication_update_pending", "http_status": code}
        if not details:
            details = send_posting_field(store, url, plan_id, "publication_details", posting_message(item))
    if details["status"] != "sent":
        return details
    return send_posting_field(store, url, plan_id, "instagram_id",
                              {"content": post_id, "allowed_mentions": {"parse": []}})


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
    for plan in waiting:
        if plan not in items:
            continue
        item = items[plan]
        payload = posting_message(item)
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
                break
    return {"status": verified["status"], "deliveries": sent, "publication_ids": publications}
