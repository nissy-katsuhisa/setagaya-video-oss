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


def discord_request(url, *, payload=None, video=None):
    headers = {"User-Agent": AGENT, "Accept": "application/json"}
    data = None
    if video is not None:
        headers["Content-Type"], data = multipart_video(payload, video)
    elif payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode()
    request = Request(url, headers=headers, data=data)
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
    manifest = store.state()[0] if waiting else None
    for plan in waiting:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                video = approved_attachment(store, manifest, plan, Path(tmp))
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                sent.append({"plan_id": plan, "status": "video_pending"})
                continue
            claim = site_action(store, "claim", {"revision": revision, "plan_id": plan})
            if claim["status"] != "claimed":
                continue
            code, message, video = send_attachment(url, claim["payload"], video, Path(tmp))
            receipt = {"plan_id": plan, "claim": claim["claim"], "status": "delivery_uncertain"}
            if delivered_video(code, message, video):
                receipt.update(status="sent", channel_id=THREAD, message_id=message["id"])
            elif code and 400 <= code < 500:
                receipt["status"] = "retry_pending"
            completed = site_action(store, "finish", receipt)
            sent.append({"plan_id": plan, "http_status": code, **completed})
            if code == 429:
                break
    return {"status": verified["status"], "deliveries": sent}
