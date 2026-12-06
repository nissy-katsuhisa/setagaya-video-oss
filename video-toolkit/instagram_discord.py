"""Send reviewed reel notifications to the fixed Discord thread from Codex Cloud."""
from base64 import b64encode
import json
import os
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

AGENT = "DiscordBot (https://suginami-reels-insights.nissy-fortst.chatgpt.site, 1.0)"
THREAD = "1579034801950949436"
PARENT = "1523274715987443822"
GUILD = "1476627734791979143"
URL_PATH = re.compile(r"/api/v10/webhooks/\d{17,22}/[A-Za-z0-9_-]{20,150}\Z")
ACTION = "/api/loop/discord/"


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


def discord_request(url, *, payload=None):
    headers = {"User-Agent": AGENT, "Accept": "application/json"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload, ensure_ascii=False).encode()
    request = Request(url, headers=headers, data=data)
    try:
        with build_opener(NoDiscordRedirect()).open(request, timeout=20) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, None
    except (OSError, URLError, ValueError):
        return None, None


def site_action(store, action, payload, *, optional=False):
    body, _ = store.request(ACTION + action, "POST", json.dumps(payload).encode(),
                            {"Content-Type": "application/json"}, optional=optional)
    return json.loads(body) if body is not None else {"status": "unavailable"}


def notify_discord(store, *, verify_only=False):
    try:
        private, public = exchange_key()
        session = site_action(store, "session", {"public_key": public}, optional=True)
        if session["status"] != "pending_verification":
            return session
        if (session["parent"], session["guild"], session["thread"]) != (PARENT, GUILD, THREAD):
            raise ValueError("Discordの送信先設定が一致しません")
        url = open_envelope(private, session["ciphertext"])
    except (OSError, subprocess.SubprocessError, KeyError):
        raise ValueError("Discord設定をCloudで開けません") from None
    code, data = discord_request(url)
    if code != 200 or not isinstance(data, dict):
        return {"status": "verification_pending", "http_status": code}
    if data.get("type") != 1 or data.get("channel_id") != PARENT or data.get("guild_id", GUILD) != GUILD:
        return {"status": "wrong_webhook_channel"}
    revision = session["revision"]
    verified = site_action(store, "verified", {"revision": revision})
    if verify_only:
        return {"status": verified["status"], "deliveries": []}
    sent = []
    for plan in verified.get("waiting", []):
        claim = site_action(store, "claim", {"revision": revision, "plan_id": plan})
        if claim["status"] != "claimed":
            continue
        code, message = discord_request(url + "?" + urlencode({"wait": "true", "thread_id": THREAD}),
                                        payload=claim["payload"])
        receipt = {"plan_id": plan, "claim": claim["claim"], "status": "delivery_uncertain"}
        if (code == 200 and isinstance(message, dict) and message.get("channel_id") == THREAD
                and re.fullmatch(r"\d{17,22}", message.get("id", ""))):
            receipt.update(status="sent", channel_id=THREAD, message_id=message["id"])
        elif code and 400 <= code < 500:
            receipt["status"] = "retry_pending"
        completed = site_action(store, "finish", receipt)
        sent.append({"plan_id": plan, "http_status": code, **completed})
        if code == 429:
            break
    return {"status": verified["status"], "deliveries": sent}
