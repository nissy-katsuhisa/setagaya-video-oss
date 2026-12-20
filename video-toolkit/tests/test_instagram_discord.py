from datetime import datetime
from email.parser import BytesParser
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from instagram_discord import (THREAD, delivered_video, multipart_video, notify_discord, notify_standalone, post_video,
                               posting_message, publication_messages, send_attachment)
from instagram_ledger import JST
from suginami_reel_v2 import STYLE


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


    def test_posting_payload_uses_confirmed_japan_time_and_full_caption(self):
        planned = {"title": "動画", "caption": "公開用の文章\n#杉並区", "hypothesis": "冒頭の離脱が減る",
                   "planned_date": "2026-12-09"}
        draft = posting_message(planned)["content"]
        self.assertIn("投稿文章（案）", draft)
        self.assertIn("2026-12-09（予定日・時刻未確定）", draft)
        actual = posting_message(planned | {"published_at": "2026-12-09T09:00:00+00:00",
                                            "caption_is_published": True})["content"]
        self.assertIn("公開用の文章\n#杉並区", actual)
        self.assertIn("2026-12-09 18:00 JST", actual)
        caption = "🟢" * 2100
        long_message = posting_message(planned | {"caption": caption})
        self.assertIn(caption, "".join(embed["description"] for embed in long_message["embeds"]))

    def test_creation_notification_skips_legacy_and_expired_videos(self):
        legacy = {"plan_id": "suginami-2026-12-20-1", "planned_date": "2026-12-20",
                  "title": "旧版", "video_sha256": "a" * 64}
        expired = {"plan_id": "suginami-2026-12-19-1", "planned_date": "2026-12-19",
                   "title": "前日のV2", "production_style": STYLE, "video_sha256": "b" * 64,
                   "instagram_post_id": "18083340192043518", "published_at": "2026-12-19T09:00:00+00:00"}
        scheduled = {"plan_id": "suginami-2026-12-20-2", "planned_date": "2026-12-20",
                     "title": "今日のV2", "production_style": STYLE, "video_sha256": "c" * 64}
        items = [legacy, expired, scheduled]
        manifest = {"discord_ready": items}
        store = Mock()
        store.state.return_value = manifest, "revision"
        waiting = {"status": "configured", "waiting": [item["plan_id"] for item in items]}

        with patch("instagram_discord.discord_connection", return_value=("webhook", {"revision": "config"})), \
                patch("instagram_discord.site_action", return_value=waiting), \
                patch("instagram_discord.datetime") as clock, \
                patch("instagram_discord.approved_attachment", side_effect=OSError) as attachment, \
                patch("instagram_discord.publication_messages", return_value=None) as publication:
            clock.now.return_value = datetime(2026, 12, 20, 0, 30, tzinfo=JST)
            result = notify_discord(store)

        self.assertEqual(result["deliveries"], [{"plan_id": scheduled["plan_id"], "status": "video_pending"}])
        self.assertEqual(attachment.call_args.args[:3], (store, manifest, scheduled["plan_id"]))
        attachment.assert_called_once()
        publication.assert_called_once_with(store, "webhook", expired)

    def test_publication_updates_video_then_posts_the_instagram_link_once(self):
        plan = "suginami-2026-12-09-1"
        actual_id = "18083340192043518"
        permalink = "https://www.instagram.com/reel/VerifiedExample/"
        video_id = "1579045804511854662"
        separate_id = "1579045804511854888"
        item = {"plan_id": plan, "title": "動画", "caption": "公開したときの文章", "caption_is_published": True,
                "hypothesis": "認知が改善する", "published_at": "2026-12-09T10:00:00+00:00",
                "instagram_post_id": actual_id, "instagram_url": permalink}

        class Store:
            state_data = {"discord_ready": [item], "discord_deliveries": {
                plan: {"video": {"message_id": video_id}},
            }}
            revision = 1

            def state(self):
                return self.state_data, self.revision

            def store_state(self, manifest, revision):
                if revision != self.revision:
                    raise AssertionError("stale fixture revision")
                self.state_data = manifest
                self.revision += 1

        store = Store()
        responses = [(200, {"id": key, "channel_id": THREAD}) for key in (video_id, separate_id)]
        with patch("instagram_discord.discord_request", side_effect=responses) as request:
            result = publication_messages(store, "https://discord.com/api/v10/webhooks/mock", item)
            repeated = publication_messages(store, "https://discord.com/api/v10/webhooks/mock", item)
        self.assertEqual(result["message_id"], separate_id)
        self.assertIsNone(repeated)
        edit, separate = request.call_args_list
        self.assertEqual(edit.kwargs["method"], "PATCH")
        self.assertNotIn("attachments", edit.kwargs["payload"])
        self.assertIn("2026-12-09 19:00 JST", edit.kwargs["payload"]["content"])
        self.assertEqual(separate.kwargs["payload"]["content"], f"**Instagram公開済み**\n{permalink}")

    def test_standalone_posts_only_the_confirmed_link_once(self):
        from hashlib import sha256
        from json import dumps

        key = "2026-12-19-vacant-homes"
        url = "https://www.instagram.com/reel/ConfirmedExample/"
        receipt = dumps({"status": "published", "media_id": "18083340192043518", "url": url}).encode()
        digest = sha256(receipt).hexdigest()

        class Store:
            manifest = {"files": {f"publishing/standalone-publications/{key}/published.json": {"sha256": digest}}}
            revision = 1

            def state(self):
                return self.manifest, self.revision

            def blob(self, identifier):
                if identifier != digest:
                    raise AssertionError("unexpected blob")
                return receipt

            def store_state(self, manifest, revision):
                if revision != self.revision:
                    raise AssertionError("stale fixture revision")
                self.manifest = manifest
                self.revision += 1

        store = Store()
        response = {"id": "1579045804511854888", "channel_id": THREAD}
        with (
            patch("instagram_discord.discord_connection", return_value=("https://discord.example/webhook", {})),
            patch("instagram_discord.discord_request", return_value=(200, response)) as send,
        ):
            sent = notify_standalone(store, key, published=True)
            repeated = notify_standalone(store, key, published=True)
        self.assertEqual(sent["status"], "sent")
        self.assertEqual(sent, repeated)
        send.assert_called_once()
        self.assertEqual(send.call_args.kwargs["payload"]["content"], f"**Instagram公開済み**\n{url}")


if __name__ == "__main__":
    unittest.main()
