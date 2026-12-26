from contextlib import ExitStack
from datetime import date, datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from instagram_cloud import Conflict, LEDGER, add_reference, local_receipts, normalized_receipt, restore, save
from instagram_discord import approved_attachment
from instagram_publish import approved_v2
from suginami_reel_v2 import OPUS, STYLE
from instagram_ledger import bind, ledger, sync
from instagram_planning import register
from instagram_production import sha256, write_json
from instagram_publish import JST, candidate, capture_attempt, publish_today
from instagram_run import editorial_packet, locations, narration_settings, occupied_slot, work_orders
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

    def publication(self, receipt):
        self.published.append(receipt)
        return receipt


class PublishingSafety(unittest.TestCase):
    day = date(2026, 12, 12)
    plan = "suginami-2026-12-12-1"
    caption = "審査済みの投稿文"
    video = b"approved video"

    def setUp(self):
        self.store = MemoryStore()
        self.manifest = {"version": 1, "files": {}}
        self.revision = self.store.store_state(self.manifest, None)
        self.api = Mock()
        self.api.check.return_value = True
        self.api.rows.return_value = []
        self.now = datetime(2026, 12, 12, 18, tzinfo=JST)

    def claim(self):
        capture_attempt(self.store, self.manifest, self.revision, self.day, self.plan, self.caption, self.video)

    def test_publish_claims_have_distinct_hashes(self):
        self.claim()
        with self.assertRaises(Conflict):
            self.claim()
        self.assertEqual(len(self.store.blobs), 2)

    def test_empty_slot_still_has_no_reviewed_reel(self):
        with patch("instagram_publish.candidate", return_value=None):
            result = publish_today(self.api, self.store, self.now, self.day)
        self.assertEqual(result, {"status": "no_reviewed_reel", "day": self.day.isoformat()})
        self.assertEqual(self.api.mock_calls, [])

    def test_quality_change_preserves_pending_reconciliation(self):
        self.claim()
        revision = self.store.revision

        def stale(*args, blocked, **kwargs):
            blocked.update(status="quality_criteria_updated", plan_id=self.plan)

        with patch("instagram_publish.candidate", side_effect=stale):
            result = publish_today(self.api, self.store, self.now, self.day)
        self.assertEqual(result["status"], "reconciliation_checked")
        self.assertEqual(result["blocked"]["status"], "quality_criteria_updated")
        self.assertEqual(result["pending"], 1)
        self.api.rows.assert_called_once()
        self.api.prepare.assert_not_called()
        self.api.graph.assert_not_called()
        self.assertEqual(self.store.revision, revision)

    def test_existing_attempt_only_reconciles(self):
        self.claim()
        with patch("instagram_publish.candidate", return_value=(self.plan, self.caption, self.video)):
            result = publish_today(self.api, self.store, self.now, self.day)
            self.assertEqual(result["status"], "awaiting_reconciliation")
            self.api.rows.return_value = [{
                "id": "180000000000001",
                "caption": self.caption,
                "media_product_type": "REELS",
                "timestamp": "2026-12-12T09:10:00+00:00",
                "permalink": "https://www.instagram.com/reel/example/",
            }]
            result = publish_today(self.api, self.store, self.now, self.day)
        self.assertEqual(result["status"], "already_published")
        self.assertEqual(self.store.published, [{"plan_id": self.plan, "media_id": "180000000000001"}])
        self.api.prepare.assert_not_called()
        self.api.graph.assert_not_called()

    def test_does_not_publish_before_the_slot_or_start_date(self):
        for now, first_day in ((self.now.replace(hour=17, minute=59), self.day),
                               (self.now, date(2026, 12, 13))):
            with self.assertRaises(ValueError):
                publish_today(self.api, self.store, now, first_day)
        self.api.check.assert_not_called()

    def test_a_different_reel_published_today_uses_the_daily_slot(self):
        self.api.rows.return_value = [{
            "caption": "先に公開された別のリール", "media_product_type": "REELS",
            "timestamp": "2026-12-12T05:00:00+00:00",
        }]
        with patch("instagram_publish.candidate", return_value=(self.plan, self.caption, self.video)):
            result = publish_today(self.api, self.store, self.now, self.day)
        self.assertEqual(result["status"], "daily_slot_used")
        self.api.prepare.assert_not_called()
        self.api.graph.assert_not_called()

    def test_ready_container_is_published_once_and_recorded(self):
        container = "180000000000002"
        media_id = "180000000000003"
        self.api.graph.side_effect = [
            {"id": media_id},
            {"id": media_id, "caption": self.caption, "media_product_type": "REELS",
             "timestamp": "2026-12-12T09:01:00+00:00", "permalink": "https://www.instagram.com/reel/example/"},
            {"is_ai_generated": True},
        ]

        def check_claim_before_upload(*args):
            self.assertEqual(len(self.store.manifest["files"]), 1)
            args[2].save("container_created", container_id=container)
            return container

        self.api.prepare.side_effect = check_claim_before_upload
        with patch("instagram_publish.candidate", return_value=(self.plan, self.caption, self.video)):
            with patch("instagram_publish.datetime", wraps=datetime) as clock:
                clock.now.return_value = self.now
                result = publish_today(self.api, self.store, self.now, self.day)
            self.assertEqual(result["status"], "published")
            self.assertIs(result["ai_info"], True)
            result = publish_today(self.api, self.store, self.now, self.day)
        self.assertEqual(result["status"], "already_published")
        self.assertEqual(self.store.published, [{"plan_id": self.plan, "media_id": media_id}])
        self.assertEqual(self.api.prepare.call_args.args[:2], (self.caption, self.video))
        self.api.prepare.assert_called_once()
        self.api.wait_until_ready.assert_called_once_with(container)
        publish_calls = [call for call in self.api.graph.call_args_list if call.args[0].endswith("/media_publish")]
        self.assertEqual(len(publish_calls), 1)
        self.assertEqual(publish_calls[0].kwargs["body"], {"creation_id": container})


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

    def test_reference_intake_registers_an_attachment_without_saving_media_or_notifying(self):
        save(self.local, self.store, initialize=True)
        ledger_entry = self.store.manifest["files"][LEDGER]
        report = {"title": "添付の参考動画", "focus": "冒頭の問い",
                  "structure": {"duration_s": 30, "beats": [
                      {"start_s": 0, "end_s": 4, "role": "hook", "summary": "生活場面"},
                      {"start_s": 4, "end_s": 30, "role": "answer", "summary": "住民が取る行動"},
                  ]}}
        report["hook_analysis"] = {
            "cue": {"at_s": 0.5, "observation": "見慣れた駅前に大きな影が出る"},
            "payoff": {"at_s": 4, "observation": "影の理由を説明する"},
            "viewer_question": "いつもの場所に何が起きたのか？",
            "why_keep_watching": "日常と異なる景色の理由を知りたくなる可能性がある。",
            "transferable_pattern": "日常の場面にひと目で分かる変化を見せ、直後に理由を返す。",
            "alternatives": ["地名への関心"],
            "evidence": [{"kind": "public_metrics", "finding": "1万再生", "basis": "公開ページの当日表示"}],
            "limits": "冒頭の維持率は不明。",
        }
        digest = "a" * 64
        self.store.notify_discord = Mock()
        result = add_reference(self.store, report, video_digest=digest)
        self.assertEqual(result["status"], "registered")
        self.assertEqual(result["path"], f"reel-analysis/attachment-{digest}/analysis.json")
        self.assertEqual(self.store.manifest["files"][LEDGER], ledger_entry)
        self.assertEqual(add_reference(self.store, report, video_digest=digest)["status"], "already_registered")
        self.assertEqual(self.store.revision, result["revision"])
        restore(self.second, self.store)
        restored = json.loads((self.second / result["path"]).read_text())
        self.assertEqual(restored["url"], "reference://attachment/" + digest)
        self.assertEqual(restored["focus"], report["focus"])
        self.assertEqual(restored["observations"][0]["observation"], "生活場面")
        self.assertEqual(restored["hook_analysis"], report["hook_analysis"])
        invalid = report["hook_analysis"] | {"payoff": {"at_s": 30, "observation": "動画外"}}
        with self.assertRaisesRegex(ValueError, "実際に確認した時刻"):
            add_reference(self.store, report | {"hook_analysis": invalid}, video_digest=digest)
        self.assertEqual(self.store.revision, result["revision"])
        self.store.notify_discord.assert_not_called()

    def test_reference_intake_retries_an_unrelated_state_change(self):
        save(self.local, self.store, initialize=True)
        store_state = self.store.store_state
        marker = {"notification-delivery": {"video": {}}}

        def retry_save(manifest, revision):
            if self.store.store_state.call_count == 1:
                store_state(self.store.manifest | {"discord_deliveries": marker}, revision)
                raise Conflict("stale")
            return store_state(manifest, revision)

        self.store.store_state = Mock(side_effect=retry_save)
        report = {"url": "https://www.instagram.com/reel/example/?igsh=tracking",
                  "structure": {"duration_s": 10, "beats": [
                      {"start_s": 0, "end_s": 10, "role": "hook", "summary": "冒頭の問い"},
                  ]}}
        outcome = add_reference(self.store, report)
        self.assertEqual(self.store.manifest["discord_deliveries"], marker)
        self.assertEqual(outcome["path"], "reel-analysis/example/analysis.json")
        self.assertEqual(self.store.store_state.call_count, 2)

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
            self.assertEqual([item["plan_id"] for item in work_orders(db, folder, day="2026-12-09")["work"]], [plan])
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

    def test_single_publication_attempt_and_standalone_schedule_keep_their_dates(self):
        publishing = self.local / "publishing"
        write_json(publishing / "instagram-api/2026-12-20_suginami-2026-12-20-1.json", {})
        write_json(publishing / "standalone-publications/release/scheduled.json", {"jst_date": "2026-12-21"})
        self.assertTrue(occupied_slot(publishing, "2026-12-20"))
        self.assertTrue(occupied_slot(publishing, "2026-12-21"))
        self.assertFalse(occupied_slot(publishing, "2026-12-22"))

    def test_publish_candidate_uses_the_exact_reviewed_handoff(self):
        day = date(2026, 12, 12)
        topics = self.local / "publishing/suginami-topics.json"
        write_json(topics, {"topics": [
            {"topic_id": f"topic-{index}", "title": f"議題{index}",
             "sources": ["https://suginami.gijiroku.com/voices/g07_Video_Search.asp"]}
            for index in (1, 2)]})
        root = self.local / "publishing/experiments"
        with ledger(self.local / LEDGER) as db:
            plan_id = register(db, datetime(2026, 12, 12, tzinfo=JST), topics,
                               self.local / "reel-analysis")["experiment_id"] + "-1"
            plan = root / plan_id / "video-plan.json"
            write_json(plan, {"title": "承認された投稿", "post_caption": "承認された投稿文"})
            video = root / plan_id / "final.mp4"
            video.write_bytes(b"exact reviewed video")
            artifact = {"plan": plan.name, "video": video.name, "plan_sha256": sha256(plan),
                        "video_sha256": sha256(video), "producer": "producer"}
            review = {"video_sha256": artifact["video_sha256"], "plan_sha256": artifact["plan_sha256"],
                      "reviewer": "reviewer", "checks": {
                          "official_facts": True, "treatment": True, "playback": True,
                      }}
            db.execute("UPDATE plans SET status='ready', artifact_json=?, review_json=? WHERE id=?",
                       (json.dumps(artifact), json.dumps(review), plan_id))
            work_orders(db, root)
        save(self.local, self.store, initialize=True)
        manifest, _ = self.store.state()
        self.assertEqual(candidate(self.store, manifest, self.second, day),
                         (plan_id, "承認された投稿文", b"exact reviewed video"))
        self.assertIsNone(candidate(self.store, manifest, self.second, date(2026, 12, 13)))
        self.assertIsNone(candidate(self.store, manifest, self.second, day, v2_only=True))

    def test_v2_gate_requires_a_matching_completed_model_record(self):
        artifact = {"production_style": STYLE}
        plan = {"production_style": STYLE, "authorship": {
            "requested_model": OPUS, "actual_models": [OPUS], "completed": True,
        }}
        self.assertTrue(approved_v2(artifact, plan))
        self.assertFalse(approved_v2({}, plan))
        self.assertFalse(approved_v2(artifact, {"production_style": STYLE}))
        self.assertFalse(approved_v2(artifact, plan | {"authorship": {"requested_model": OPUS,
                                                                    "actual_models": [OPUS], "completed": False}}))


    def test_both_videos_keep_the_same_narration_voice(self):
        profile = narration_settings(self.local, "suginami-2026-12-09", "openjtalk")
        self.assertEqual(profile, narration_settings(self.local, "suginami-2026-12-09", "openjtalk"))
        self.assertIn("CC BY 3.0", profile["credit"])
        with self.assertRaises(ValueError):
            narration_settings(self.local, "suginami-2026-12-09", "gemini")

    def test_discord_queues_completed_videos_before_review_and_reads_the_hashed_script(self):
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
            script = {"title": "審査用の題名", "scenes": [
                {"kind": "explanation", "narration_text": "議会で説明された内容です。"}]}
            write_json(plan, script)
            video = plan.parent / "final.mp4"
            video.write_bytes(b"approved video")
            artifact = {"plan_sha256": sha256(plan), "video": video.name, "video_sha256": sha256(video)}
            db.execute("UPDATE plans SET status='review', review_json=NULL, artifact_json=? WHERE id=?",
                       (json.dumps(artifact), plan_id))
        save(self.local, self.store, initialize=True)
        [legacy_notice] = self.store.manifest["discord_ready"]
        self.assertNotIn("video_sha256", legacy_notice)
        self.assertNotIn("production_style", legacy_notice)
        with self.assertRaisesRegex(ValueError, "完成V2動画"):
            approved_attachment(self.store, self.store.manifest, plan_id, self.second)

        script.update(production_style=STYLE, authorship={
            "requested_model": OPUS, "actual_models": [OPUS], "completed": True,
        })
        write_json(plan, script)
        with ledger(self.local / LEDGER) as db:
            artifact.update(production_style=STYLE, plan_sha256=sha256(plan))
            db.execute("UPDATE plans SET artifact_json=? WHERE id=?", (json.dumps(artifact), plan_id))
        result = save(self.local, self.store)
        [notice] = self.store.manifest["discord_ready"]
        self.assertEqual(notice["plan_id"], plan_id)
        self.assertTrue(notice["review_pending"])
        self.assertEqual(notice["production_style"], STYLE)
        self.assertEqual(notice["video_sha256"], sha256(video))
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
        with self.assertRaisesRegex(ValueError, "完成V2動画"):
            approved_attachment(self.store, self.store.manifest, plan_id, self.second)

        published_id = "18083340192043518"
        with ledger(self.local / LEDGER) as db:
            db.execute("UPDATE plans SET status='ready', review_json='{}' WHERE id=?", (plan_id,))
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
