from contextlib import ExitStack
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from instagram_cloud import Conflict, LEDGER, local_receipts, normalized_receipt, restore, save
from instagram_ledger import ledger, sync
from instagram_planning import register
from instagram_production import write_json
from instagram_run import narration_settings, work_orders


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
        self.assertEqual(self.store.dashboard()["hypotheses"][0]["posts"][0]["status"], "ready")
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


if __name__ == "__main__":
    unittest.main()
