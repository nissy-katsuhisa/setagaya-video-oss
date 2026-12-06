from email.parser import BytesParser
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from instagram_discord import THREAD, delivered_video, multipart_video, post_video, send_attachment


class DiscordVideo(unittest.TestCase):
    def test_video_uses_discord_multipart_fields_and_the_fixed_thread(self):
        with tempfile.TemporaryDirectory() as folder:
            video = Path(folder) / "example.mp4"
            video.write_bytes(b"video bytes")
            content_type, body = multipart_video({"content": "通知"}, video)
            envelope = content_type.encode("ascii")
            message = BytesParser().parsebytes(b"Content-Type: " + envelope + b"\r\n\r\n" + body)
            meta, file = message.get_payload()
            self.assertEqual(meta.get_param("name", header="content-disposition"), "payload_json")
            self.assertEqual(json.loads(meta.get_payload(decode=True)), {
                "content": "通知", "attachments": [{"id": 0, "filename": video.name}],
            })
            self.assertEqual(file.get_param("name", header="content-disposition"), "files[0]")
            self.assertEqual(file.get_content_type(), "video/mp4")
            self.assertEqual(file.get_payload(decode=True), video.read_bytes())
            response = {"channel_id": THREAD, "id": "1579045804511854662",
                        "attachments": [{"filename": video.name, "size": video.stat().st_size}]}
            with patch("instagram_discord.discord_request", return_value=(200, response)) as send:
                status, result = post_video("https://discord.com/api/v10/webhooks/mock", {"content": "通知"}, video)
            self.assertEqual(parse_qs(urlsplit(send.call_args.args[0]).query), {
                "wait": ["true"], "thread_id": [THREAD]})
            self.assertTrue(delivered_video(status, result, video))
            self.assertFalse(delivered_video(status, response | {"attachments": []}, video))

    def test_definite_size_rejection_uses_small_copy_once(self):
        with tempfile.TemporaryDirectory() as folder:
            workspace = Path(folder)
            original, copy = workspace / "original.mp4", workspace / "small.mp4"
            original.write_bytes(b"large")
            with patch("instagram_discord.SMALL_VIDEO_BYTES", 3), \
                    patch("instagram_discord.playable_video", return_value=copy) as compress, \
                    patch("instagram_discord.post_video", side_effect=[(413, None), (200, {})]) as send:
                self.assertEqual(send_attachment("url", {}, original, workspace), (200, {}, copy))
            self.assertEqual(send.call_count, 2)
            compress.assert_called_once_with(original, workspace / "smaller", limit=3)

            with patch("instagram_discord.post_video", return_value=(None, None)) as send:
                self.assertEqual(send_attachment("url", {}, original, workspace), (None, None, original))
            self.assertEqual(send.call_count, 1)


if __name__ == "__main__":
    unittest.main()
