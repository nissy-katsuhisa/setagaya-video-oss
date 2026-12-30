from datetime import datetime, timedelta
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from instagram_cloud import save
from instagram_content import content_examples
from instagram_ledger import JST, bind, ledger, sync
from instagram_planning import instructions, register
from instagram_production import read_json, review, sha256, write_json
from instagram_preflight import inspect_slot
from instagram_publish import candidate, publish_today
from instagram_run import locations, work_orders
from suginami_minutes import verified_topics
from suginami_motion import alternating_intervals
from suginami_quality import quality_passes
from suginami_reel_v2 import (
    ASTRA, ASTRA_ATTEMPT, ASTRA_PROVENANCE, CHECK_CAPTIONS, OPUS, STYLE, VOICE, astra_task,
    approve_replacement, finish, stage_replacement,
)
from suginami_usage import completed_cost
from test_instagram_cloud import MemoryStore
from test_suginami_minutes import source


ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Default,DejaVu Sans,86,&H0000FFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Test
"""


class ReelV2Tests(unittest.TestCase):
    def test_flicker_flags_repeated_local_changes_and_requires_frame_review(self):
        background = Image.new("L", (144, 256), color=30)
        flash = background.copy()
        flash.paste(230, (32, 64, 43, 75))
        self.assertEqual(alternating_intervals([background] * 10 + [flash] * 10), [])
        intervals = alternating_intervals([background, flash] * 6)
        self.assertEqual(intervals, [[0.0, 0.367]])
        plan = {"quality_criteria": {"steady_render": "コマ送り"},
                "duration_seconds": 2, "flicker_intervals_s": intervals}
        result = {"checks": {"steady_render": True},
                  "quality_evidence": {"steady_render": {"at_s": [1], "observation": "カットを確認"}}}
        with self.assertRaisesRegex(ValueError, "ちらつき候補"):
            quality_passes(plan, result)
        result["quality_evidence"]["steady_render"]["at_s"] = [0.2]
        self.assertTrue(quality_passes(plan, result))

    def test_typesetting_checks_authored_line_breaks_and_visible_size(self):
        check = runpy.run_path(str(CHECK_CAPTIONS))["check_ass_layout"]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "captions.ass"

            def source(text):
                path.write_text(ASS.replace(",,Test", ",," + text), encoding="utf-8")

            source(r"公園へ\N行こう")
            check(path)
            for text in (r"バ{\b1}\Nスに乗る", r"ここへ\n、集合", r"{\q0}集合",
                         r"{\fs60}集合", r"{\fscy70}集合"):
                with self.subTest(text=text):
                    source(text)
                    with self.assertRaises(ValueError):
                        check(path)
            source(r"{\fs96}読みやすい")
            check(path)
            path.write_text(ASS.replace("WrapStyle: 2", "WrapStyle: 0"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "WrapStyle"):
                check(path)

    def test_v2_runs_packaging_and_existing_review_handoff(self):
        for model in (OPUS, ASTRA):
            with self.subTest(model=model):
                self.check_v2_review_handoff(model)

    def check_v2_review_handoff(self, model):
        with TemporaryDirectory() as tmp:
            local = Path(tmp)
            database, production, _, _ = locations(local)
            evidence = source("子育て相談", 1, 2)
            topics = verified_topics({"topics": [evidence, source("公園整備", 3, 4)]})
            queue = local / "topics.json"
            write_json(queue, {"topics": topics})
            with ledger(database) as db:
                now = datetime(2026, 12, 26, 9, 30, tzinfo=JST)
                registered = register(db, now, queue, local / "references")
                plan = instructions(db, registered["experiment_id"])[0]
                plan_id = plan["plan_id"]
                package = local / "editorial" / plan_id / "v2"
                write_json(package / "evidence.json", evidence)
                profile = {"audience": "保護者", "opening_line": "どこに相談できますか？",
                           "answer_at_s": 0.6, "takeaway": "相談窓口が分かる"}
                write_json(package / "package.json", {
                    "content_profile": profile,
                    "title": "子育て相談のテスト", "credits": "Three.js MIT",
                    "narration_voice": VOICE, "change": plan["change"],
                    "treatment_evidence": [{"start_s": 0, "end_s": 0.9, "description": "冒頭字幕"}],
                })
                (package / "scene").mkdir()
                (package / "scene" / "main.mjs").write_text("// integration fixture\n")
                for name in ("narration-display.txt", "narration-reading.txt", "opus-brief.md", "post-caption.txt"):
                    (package / name).write_text("子育て相談のテスト", encoding="utf-8")
                (package / "captions.ass").write_text(ASS, encoding="utf-8")
                provenance = {"requested_model": model, "actual_models": [model], "completed": True}
                metadata = package / "opus-model-provenance.json"
                if model == ASTRA:
                    metadata = package / ASTRA_PROVENANCE
                    execution_id = "a" * 32
                    provenance.update(execution="codex-subagent", execution_id=execution_id,
                                      agent_task=astra_task(execution_id), plan_id=plan_id)
                    write_json(metadata, provenance | {"agent_task": "/root/other"})
                    with self.assertRaisesRegex(ValueError, "Astra"):
                        finish(db, plan_id, package, production, "test-producer")
                write_json(metadata, provenance | {"actual_models": ["different-model"]})
                with self.assertRaisesRegex(ValueError, "Opus|Astra"):
                    finish(db, plan_id, package, production, "test-producer")
                write_json(metadata, provenance)
                if model == ASTRA:
                    write_json(package / ASTRA_ATTEMPT, provenance | {"status": "rendered"})
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                                "color=s=1080x1920:r=30:d=1", "-c:v", "libx264", "-threads", "2",
                                str(package / "silent.mp4")], check=True)
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                                "sine=frequency=300:sample_rate=48000:duration=1", "-c:a", "aac",
                                str(package / "mix.m4a")], check=True)
                artifact = finish(db, plan_id, package, production, "test-producer")
                self.assertEqual(artifact["production_style"], STYLE)
                folder = production / plan_id
                self.assertEqual(sha256(folder / "final.mp4"), artifact["video_sha256"])
                work_orders(db, production)
                request = read_json(folder / "review-request.json")
                self.assertEqual(request["artifact"], artifact)
                self.assertEqual(request["content_profile"], profile)
                checks = dict.fromkeys(("official_facts", "treatment", "playback", "question_notice", "official_minutes"), True)
                report = artifact | {"reviewer": "independent", "checks": checks, "notes": "fixture"}
                with self.assertRaisesRegex(ValueError, "内容記録"):
                    review(db, plan_id, production, report)
                checks["content_profile"] = True
                rubric = request["quality_criteria"]
                self.assertEqual(read_json(folder / "production.json")["quality_criteria"], rubric)
                with self.assertRaisesRegex(ValueError, "品質審査"):
                    review(db, plan_id, production, report)
                checks.update(dict.fromkeys(rubric, True))
                report["quality_evidence"] = {
                    key: {"at_s": [0.2, 0.7], "observation": "テスト映像の再生位置を照合"}
                    for key in rubric
                }
                cuts = report["quality_evidence"]["animated_cuts"]
                cuts["at_s"] = [0.2, 0.2]
                with self.assertRaisesRegex(ValueError, "切替"):
                    review(db, plan_id, production, report)
                cuts["at_s"] = [0.2, 0.7]
                report["quality_evidence"]["music_energy"]["at_s"] = [2]
                with self.assertRaisesRegex(ValueError, "再生位置"):
                    review(db, plan_id, production, report)
                report["quality_evidence"]["music_energy"]["at_s"] = [0.8]
                failed = report | {"checks": checks | {"steady_render": False}}
                self.assertEqual(review(db, plan_id, production, failed)["status"], "production")
                self.assertFalse(work_orders(db, production)["ready"])
                artifact = finish(db, plan_id, package, production, "test-producer")
                report.update(artifact)
                self.assertEqual(review(db, plan_id, production, report)["status"], "ready")
                handoff = work_orders(db, production)["ready"][0]
                store = MemoryStore()
                save(local, store, initialize=True)
                if model == ASTRA:
                    self.assertIn("Claude直接API未使用", completed_cost(store, store.manifest, plan_id))
                with TemporaryDirectory() as tmp_publish:
                    published_input = candidate(store, store.manifest, Path(tmp_publish), now.date(), v2_only=True)
                    self.assertEqual(published_input[0], plan_id)
                before = store.revision
                checked = inspect_slot(store, now.date(), plan_id)
                self.assertEqual(checked["status"], "reviewed")
                self.assertEqual(checked["hashes"]["video"], artifact["video_sha256"])
                self.assertEqual(inspect_slot(store, now.date(), "other")["status"], "plan_mismatch")
                self.assertEqual(inspect_slot(store, now.date(), plan_id, "0"*64)["status"], "hash_mismatch")
                self.assertEqual(inspect_slot(store, now.date(), plan_id, checked["fingerprint"]), checked)
                store.published.append({"plan_id": plan_id})
                self.assertEqual(inspect_slot(store, now.date())["status"], "inspect_only")
                store.published.clear()
                self.assertEqual(store.revision, before)
                # Same keys, different wording between morning review and the evening slot.
                changed = rubric | {"plain_opening": rubric["plain_opening"] + " 追加の確認"}
                api = Mock()
                revision = store.revision
                with patch("suginami_quality.owner_criteria", return_value=changed):
                    stale_check = inspect_slot(store, now.date())
                    self.assertEqual(stale_check["status"], "quality_criteria_updated")
                    self.assertEqual(stale_check["changed_keys"], ["plain_opening"])
                    result = publish_today(api, store, now.replace(hour=18, minute=0), now.date(), v2_only=True)
                    self.assertEqual(result, {"status": "quality_criteria_updated", "day": now.date().isoformat(),
                                              "plan_id": plan_id, "changed_keys": ["plain_opening"]})
                    self.assertEqual(api.mock_calls, [])
                    self.assertEqual(store.revision, revision)
                    self.assertEqual(store.published, [])
                with patch("suginami_quality.owner_criteria", return_value=rubric | {"new_issue": "追加した原則"}):
                    stale = work_orders(db, production, day=plan["planned_date"])
                    self.assertEqual(stale["ready"], [])
                    self.assertEqual(stale["work"][0]["action"], "replace_ready")
                    with TemporaryDirectory() as tmp_publish:
                        self.assertIsNone(candidate(store, store.manifest, Path(tmp_publish), now.date(), v2_only=True))
                self.assertIn("出典　杉並区議会 会議録（2026年5月26日・テスト議員）", handoff["caption"])
                self.assertNotIn("https://", handoff["caption"])
                saved = read_json(folder / "video-plan.json")
                self.assertEqual(saved["source_evidence"], evidence)
                self.assertEqual(saved["content_profile"], profile)
                self.assertEqual(saved["instagram_experiment"]["sources"], plan["sources"])
                self.assertNotIn("AI合成音声", handoff["caption"])
                self.assertNotIn("Three.js MIT", handoff["caption"])
                self.assertEqual(saved["music_and_map_credits"], "Three.js MIT")
                self.assertEqual(artifact["video_sha256"], handoff["sha256"])

                (package / "post-caption.txt").write_text("差し替えた投稿文", encoding="utf-8")
                package_metadata = package / "package.json"
                write_json(package_metadata, read_json(package_metadata) | {"public_credits": "楽曲『サンプル』 作曲 テスト作者"})
                staged = stage_replacement(db, local, plan_id, "replacement-producer", now=now)
                self.assertEqual(work_orders(db, production)["ready"][0], handoff)
                replacement = read_json(Path(staged["review_request"]))
                self.assertEqual(replacement["quality_criteria"], rubric)
                replacement_report = replacement["artifact"] | {
                    "quality_evidence": report["quality_evidence"],
                    "reviewer": "replacement-reviewer", "checks": checks | {"caption_sources": True}, "notes": "fixture",
                    "caption_sha256": replacement["caption_sha256"],
                }
                negative = replacement_report | {"checks": replacement_report["checks"] | {"natural_breaks": False}}
                with self.assertRaisesRegex(ValueError, "独立審査"):
                    approve_replacement(db, local, plan_id, staged["candidate"], negative, now=now)
                self.assertEqual(work_orders(db, production)["ready"][0], handoff)

                attempt = local / "publishing" / "instagram-api" / f"{plan['planned_date']}_{plan_id}.json"
                write_json(attempt, {"attempt": True})
                with self.assertRaisesRegex(ValueError, "公開処理"):
                    approve_replacement(db, local, plan_id, staged["candidate"], replacement_report, now=now)
                attempt.unlink()

                activated = approve_replacement(db, local, plan_id, staged["candidate"], replacement_report, now=now)
                updated = work_orders(db, production)["ready"][0]
                self.assertEqual(activated["status"], "ready")
                self.assertEqual(updated["plan_id"], handoff["plan_id"])
                self.assertEqual(updated["planned_date"], handoff["planned_date"])
                self.assertIn("差し替えた投稿文", updated["caption"])
                self.assertIn("楽曲『サンプル』 作曲 テスト作者", updated["caption"])
                self.assertNotIn("Three.js MIT", updated["caption"])
                archived = Path(staged["review_request"]).parent / "previous-approval/publication-handoff.json"
                self.assertEqual(read_json(archived), handoff)

                sync(db, [{"media_id": "1234", "published_at": now.isoformat(),
                           "observed_at": (now + timedelta(hours=24)).isoformat(),
                           "source": "graph", "hook_skip_rate": 38}])
                later = now + timedelta(days=2)
                self.assertEqual(content_examples(db, later, local / "publishing", "hook_skip_rate", "graph"), [])
                bind(db, plan_id, "1234", later)
                examples = content_examples(db, later, local / "publishing", "hook_skip_rate", "graph")
                self.assertEqual(examples[0]["content"], profile)
                self.assertEqual(examples[0]["checkpoints"]["24"]["value"], 38)


if __name__ == "__main__":
    unittest.main()
