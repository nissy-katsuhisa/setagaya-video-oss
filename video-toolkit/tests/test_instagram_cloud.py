from contextlib import ExitStack
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from instagram_cloud import Conflict, LEDGER, local_receipts, normalized_receipt, restore, save
from instagram_discord import approved_attachment
from instagram_ledger import bind, ledger, sync
from instagram_planning import register
from instagram_production import write_json
from instagram_run import editorial_packet, locations, narration_settings, work_orders
from suginami_sources import QUESTION_FIELDS, RECORDING_FIELDS, SPEECH_FIELDS, topic_id, write_csv


class MemoryStore:
    def __init__(self):
        self.manifest, self.revision = None, None
        self.blobs = {}
        self.published = []

    def state(self):
        return self.manifest, self.revision

    def store_state(self, manifest, revision):
        if revision != self.revision:
            raise Conflict("stale")
        self.manifest = manifest
        self.revision = str(int(self.revision or "0") + 1)
        return self.revision

    def ensure_blob(self, digest, data):
        self.blobs.setdefault(digest, data)

    def blob(self, digest):
        return self.blobs[digest]

    def dashboard(self):
        return {"hypotheses": self.manifest["hypotheses"]}

    def notify_discord(self):
        return {"status":"configured", "queued": len(self.manifest.get("discord_ready", []))}

    def receipts(self):
        return iter(self.published)


class CloudPipeline(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        parent = Path(resources.enter_context(tempfile.TemporaryDirectory()))
        self.local, self.second = parent / "first", parent / "next"
        self.store = MemoryStore()
        with ledger(self.local / LEDGER) as db:
            sync(db, [{"media_id": "800000000000000000", "published_at": "2026-12-01T10:00:00+00:00"}])
        write_json(self.local / "reel-analysis/first/analysis.json",
                   {"url": "https://www.instagram.com/reel/example/", "observations": []})
        self.asset = self.local / "assets/test.mp4"
        self.asset.parent.mkdir()
        self.asset.write_bytes(b"fixture MP4")

    def test_fresh_root_restores_and_reuses_exact_state(self):
        self.assertEqual(save(self.local, self.store, initialize=True)["files"], 3)
        self.assertTrue(restore(self.second, self.store)["restored"])
        self.assertEqual((self.second / "assets/test.mp4").read_bytes(), b"fixture MP4")
        self.assertTrue((self.second / "reel-analysis/first/analysis.json").is_file())
        with ledger(self.second / LEDGER) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM posts").fetchone()[0], 1)
        self.assertFalse(save(self.second, self.store)["changed"])

    def test_concurrent_writer_cannot_replace_newer_state(self):
        save(self.local, self.store, initialize=True)
        restore(self.second, self.store)
        self.asset.write_bytes(b"newer")
        saved = save(self.local, self.store)
        with self.assertRaises(Conflict):
            save(self.second, self.store)
        self.assertEqual(self.store.revision, saved["revision"])
        restore(self.second, self.store)
        self.assertEqual((self.second / "assets/test.mp4").read_bytes(), b"newer")

    def test_receipts_orders_and_grid_share_the_same_state(self):
        topics = self.local / "publishing/suginami-topics.json"
        write_json(topics, {"topics": [
            {"topic_id": f"topic-{index}", "title": f"議題{index}",
             "sources": ["https://suginami.gijiroku.com/voices/g07_Video_Search.asp"]}
            for index in (1, 2)]})
        folder = self.local / "publishing/experiments"
        with ledger(self.local / LEDGER) as db:
            now = datetime(2026, 12, 9, tzinfo=timezone.utc)
            plan = register(db, now, topics, self.local / "reel-analysis")["experiment_id"] + "-1"
            self.assertEqual([item["action"] for item in work_orders(db, folder)["work"]], ["produce", "produce"])
            db.execute("UPDATE plans SET status='review', artifact_json=? WHERE id=?", (json.dumps({
                "video": "final.mp4", "video_sha256": "verified",
            }), plan))
            self.assertEqual(work_orders(db, folder)["work"][0]["action"], "independent_review")
            db.execute("UPDATE plans SET status='ready' WHERE id=?", (plan,))
            self.assertEqual(work_orders(db, folder)["ready"][0]["plan_id"], plan)
        save(self.local, self.store, initialize=True)
        entry = self.store.dashboard()["hypotheses"][0]["posts"][0]
        self.assertEqual(entry["status"], "ready")
        self.assertEqual(entry["planId"], plan)
        self.assertEqual(entry["date"], "2026-12-09")
        self.assertIsNone(entry["publishedAt"])
        self.store.published.append(normalized_receipt(plan, media_id="23939498324938"))
        restore(self.second, self.store)
        self.assertEqual(local_receipts(self.second, self.store), {"receipts": 1})
        self.assertEqual(local_receipts(self.second, self.store), {"receipts": 1})
        self.assertTrue((self.second / "publishing/instagram-publications" / (plan + ".json")).is_file())

    def test_both_videos_keep_the_same_narration_voice(self):
        profile = narration_settings(self.local, "suginami-2026-12-09", "openjtalk")
        self.assertEqual(profile, narration_settings(self.local, "suginami-2026-12-09", "openjtalk"))
        self.assertIn("CC BY 3.0", profile["credit"])
        with self.assertRaises(ValueError):
            narration_settings(self.local, "suginami-2026-12-09", "gemini")

    def test_discord_queues_only_ready_videos_and_reads_the_approved_script(self):
        from instagram_production import sha256

        topics = self.local / "publishing/suginami-topics.json"
        write_json(topics, {"topics": [
            {"topic_id": f"topic-{index}", "title": f"議題{index}",
             "sources": ["https://suginami.gijiroku.com/voices/g07_Video_Search.asp"]}
            for index in (1, 2)]})
        with ledger(self.local / LEDGER) as db:
            now = datetime(2026, 12, 9, tzinfo=timezone.utc)
            experiment = register(db, now, topics, self.local / "reel-analysis")["experiment_id"]
            plan_id = experiment + "-1"
            plan = self.local / "publishing" / "experiments" / plan_id / "video-plan.json"
            write_json(plan, {"title": "審査済みの題名", "scenes": [
                {"kind": "explanation", "narration_text": "議会で説明された内容です。"}]})
            video = plan.parent / "final.mp4"
            video.write_bytes(b"approved video")
            db.execute("UPDATE plans SET status='ready', review_json='{}', artifact_json=? WHERE id=?",
                       (json.dumps({"plan_sha256": sha256(plan), "video": video.name,
                                    "video_sha256": sha256(video)}), plan_id))
        result = save(self.local, self.store, initialize=True)
        [notice] = self.store.manifest["discord_ready"]
        self.assertEqual(notice["plan_id"], plan_id)
        self.assertEqual(notice["summary"], "議会で説明された内容です。")
        self.assertIn("議会で説明された内容です。", notice["caption"])
        self.assertFalse(notice["caption_is_published"])
        self.assertIsNone(notice["instagram_post_id"])
        self.assertEqual(result["discord"]["queued"], 1)
        attachment = approved_attachment(self.store, self.store.manifest, plan_id, self.second)
        self.assertEqual(attachment.read_bytes(), b"approved video")
        write_json(plan, {"title": "未審査の変更", "scenes": [
            {"kind": "explanation", "narration_text": "審査後に変更された文章です。"}]})
        video.write_bytes(b"unapproved replacement")
        save(self.local, self.store)
        self.assertEqual(self.store.manifest["discord_ready"][0]["summary"], "")
        with self.assertRaisesRegex(ValueError, "審査済みMP4"):
            approved_attachment(self.store, self.store.manifest, plan_id, self.second)

        published_id = "18083340192043518"
        with ledger(self.local / LEDGER) as db:
            sync(db, [{"media_id": published_id, "published_at": "2026-12-09T09:00:00+00:00",
                       "title": "実際の投稿文章\n\n#杉並区"}])
            bind(db, plan_id, published_id, datetime(2026, 12, 10, tzinfo=timezone.utc))
        save(self.local, self.store)
        first, second = self.store.dashboard()["hypotheses"][0]["posts"]
        self.assertEqual(first["publishedAt"], "2026-12-09T09:00:00.000000+00:00")
        self.assertEqual(first["status"], "published")
        self.assertIsNone(second["publishedAt"])
        posted = self.store.manifest["discord_ready"][0]
        self.assertTrue(posted["caption_is_published"])
        self.assertEqual(posted["caption"], "実際の投稿文章\n\n#杉並区")
        self.assertEqual(posted["instagram_post_id"], published_id)
        self.assertTrue(posted["published_at"].startswith("2026-12-09T09:00:00"))

    def test_editorial_packet_points_to_recording_after_cloud_restore(self):
        database, _, sources, topics = locations(self.local)
        url = "https://suginami.gijiroku.com/voices/g07_Video_View.asp?SrchID=123"
        row = {"date": "2026-11-20", "speaker": "議員", "question": "議題", "official_url": url,
               "recording_url": url, "parent": "一般質問"}
        identifier = topic_id(row)
        write_csv(sources / "questions.csv", QUESTION_FIELDS, [row])
        write_csv(sources / "speeches.csv", SPEECH_FIELDS, [])
        write_json(sources / "sources.json", {"documents": []})
        (sources / "intake.mp4").write_bytes(b"official recording fixture")
        write_csv(sources / "recordings.csv", RECORDING_FIELDS, [
            {"id": "fixture", "type": "archive", "date": row["date"], "official_url": url,
             "media_file": "intake.mp4", "media_sha256": "checked", "duration_s": 10},
        ])
        write_json(topics, {"topics": [
            {"topic_id": item, "title": item, "sources": [url]} for item in (identifier, "other-topic")
        ]})
        with ledger(database) as db:
            now = datetime(2026, 12, 9, tzinfo=timezone.utc)
            plan = register(db, now, topics, self.local / "reel-analysis")["experiment_id"] + "-1"
        evidence = self.local / "editorial" / "evidence.json"
        write_json(evidence, {"clips": [
            {"id": role, "recording_id": "fixture", "question_id": identifier, "role": role, "speaker": "発言者",
             "start_s": start, "end_s": start + 1, "quote": "例示の発言"}
            for role, start in (("question", 1), ("answer", 4))
        ]})
        with patch("editorial.inspect_recording", return_value=("checked", 10)):
            editorial_packet(self.local, plan, evidence)
        save(self.local, self.store, initialize=True)
        restore(self.second, self.store)
        packet = self.second / "editorial" / plan / "input.json"
        clip = json.loads(packet.read_text())["clips"]["answer"]
        self.assertFalse(Path(clip["path"]).is_absolute())
        self.assertEqual((packet.parent / clip["path"]).resolve(), self.second / "collection/suginami/intake.mp4")


if __name__ == "__main__":
    unittest.main()
