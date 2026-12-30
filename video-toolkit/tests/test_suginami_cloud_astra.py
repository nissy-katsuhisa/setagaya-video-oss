from datetime import datetime
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from instagram_cloud import LEDGER, restore, save
from instagram_ledger import JST, ledger
from instagram_planning import register
from instagram_production import read_json, write_json
from suginami_cloud_astra import INPUTS, claim_astra, render_astra
from suginami_minutes import verified_topics
from suginami_reel_v2 import ASTRA, ASTRA_ATTEMPT, ASTRA_PROVENANCE, astra_authorship
from test_instagram_cloud import MemoryStore
from test_suginami_minutes import source


class CloudAstra(unittest.TestCase):
    def setUp(self):
        stage = tempfile.TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        workspace = Path(stage.name)
        self.local = workspace / "local"
        now = datetime(2026, 12, 31, 9, 30, tzinfo=JST)
        clock = self.enterContext(patch("suginami_cloud_astra.datetime"))
        clock.now.return_value = now
        self.renderer = self.enterContext(patch("suginami_cloud_astra.renderer"))
        self.notice = self.enterContext(patch("suginami_cloud_astra.notify_astra", return_value={"status": "sent"}))
        evidence = source("テスト議題", 1, 2)
        topics = workspace / "topics.json"
        write_json(topics, {"topics": verified_topics({"topics": [evidence]})})
        with ledger(self.local / LEDGER) as db:
            register(db, now, topics, workspace / "references", daily=True)
            self.plan = db.execute("SELECT id FROM plans").fetchone()[0]
        self.package = self.local / "editorial" / self.plan / "v2"
        self.package.mkdir(parents=True)
        for name in INPUTS:
            (self.package / name).write_text(name)
        write_json(self.package / "evidence.json", evidence)
        write_json(self.package / "speech-timing.json", {"frames": 15})
        self.store = MemoryStore()
        save(self.local, self.store, initialize=True)
        self.render = self.enterContext(patch("suginami_cloud_astra.render", side_effect=self.write_video))
        self.three = workspace / "three.module.js"
        self.three.write_text("offline test library")
        self.enterContext(patch("suginami_cloud_astra.THREE_SHA256",
                                sha256(self.three.read_bytes()).hexdigest()))

    def write_video(self, package, frames):
        self.assertEqual(frames, 15)
        (package / "silent.mp4").write_bytes(b"test frames")

    def claim(self, local=None):
        return claim_astra(local or self.local, self.store, self.plan, "connection_error", "unavailable")

    def finish(self, task):
        return render_astra(self.local, self.store, self.plan, task, self.three)

    def test_shared_claim_and_agent_completion(self):
        record = self.claim()
        self.assertEqual(record["status"], "claimed")
        self.assertEqual(record["requested_model"], ASTRA)
        self.assertEqual(self.claim()["status"], "inspect_only")
        second = self.local.parent / "second"
        second.mkdir()
        restore(second, self.store)
        self.assertEqual(self.claim(second)["status"], "inspect_only")
        self.renderer.assert_called_once()
        self.notice.assert_called_once_with(self.store, self.plan)
        self.assertEqual(record["notification"], "sent")
        scene = self.package / "scene"
        scene.mkdir()
        (scene / "index.html").write_text("<html></html>")
        with self.assertRaisesRegex(ValueError, "担当"):
            self.finish("/root/unrelated")
        self.assertFalse((self.package / ASTRA_PROVENANCE).exists())
        self.assertEqual(self.finish(record["agent_task"])["status"], "rendered")
        self.assertEqual(self.finish(record["agent_task"])["status"], "rendered")
        self.render.assert_called_once()
        self.assertTrue(astra_authorship(read_json(self.package / ASTRA_PROVENANCE), self.plan))
        self.assertEqual(read_json(self.package / ASTRA_ATTEMPT)["status"], "rendered")

    def test_changed_inputs_and_unverified_scene_are_rejected(self):
        record = self.claim()
        with self.assertRaisesRegex(ValueError, "シーン"):
            self.finish(record["agent_task"])
        (self.package / "narration-reading.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError, "入力"):
            self.finish(record["agent_task"])
        self.render.assert_not_called()
        self.assertFalse((self.package / ASTRA_PROVENANCE).exists())

    def test_existing_opus_work_is_not_regenerated(self):
        write_json(self.package / "cloud-opus-attempt.json", {"status": "started"})
        self.assertEqual(self.claim()["status"], "inspect_only")
        self.renderer.assert_not_called()
        self.notice.assert_not_called()
        self.assertFalse((self.package / ASTRA_ATTEMPT).exists())
