from datetime import datetime, timedelta
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from instagram_content import content_examples
from instagram_ledger import JST, bind, ledger, sync
from instagram_planning import instructions, register
from instagram_production import read_json, review, sha256, write_json
from instagram_run import locations, work_orders
from suginami_minutes import verified_topics
from suginami_reel_v2 import OPUS, STYLE, VOICE, approve_replacement, finish, stage_replacement
from test_suginami_minutes import source


ASS = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Default,DejaVu Sans,62,&H0000FFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,Test
"""


class ReelV2Tests(unittest.TestCase):
    def test_v2_runs_packaging_and_existing_review_handoff(self):
        with TemporaryDirectory() as tmp:
            local = Path(tmp)
            database, production, _, _ = locations(local)
            evidence = source("子育て相談", 1, 2)
            topics = verified_topics({"topics": [evidence, source("公園整備", 3, 4)]})
            queue = local / "topics.json"
            write_json(queue, {"topics": topics})
            with ledger(database) as db:
                now = datetime(2026, 12, 20, 9, 30, tzinfo=JST)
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
                metadata = package / "opus-model-provenance.json"
                write_json(metadata, {"requested_model": OPUS, "actual_models": ["different-model"], "completed": True})
                with self.assertRaisesRegex(ValueError, "Opus"):
                    finish(db, plan_id, package, production, "test-producer")
                write_json(metadata, {"requested_model": OPUS, "actual_models": [OPUS], "completed": True})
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
                self.assertEqual(review(db, plan_id, production, report)["status"], "ready")
                handoff = work_orders(db, production)["ready"][0]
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
                replacement_report = replacement["artifact"] | {
                    "reviewer": "replacement-reviewer", "checks": checks | {"caption_sources": True}, "notes": "fixture",
                    "caption_sha256": replacement["caption_sha256"],
                }
                negative = replacement_report | {"checks": checks | {"playback": False}}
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
