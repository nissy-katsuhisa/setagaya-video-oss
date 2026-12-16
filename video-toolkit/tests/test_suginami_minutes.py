from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

from instagram_ledger import JST, ledger
from instagram_planning import instructions, register
from instagram_production import review, write_json
from instagram_run import locations, minutes_candidate
from suginami_minutes import MODE, verified_topics


def source(title, q, a):
    def speech(name, huid, quote):
        url = f"https://suginami.gijiroku.com/voices/voices/cgi/voiweb.exe?ACT=203&FINO=3118&HUID={huid}#HUID{huid}"
        return {"speaker": name, "url": url, "quote": quote}

    return {"notice_url": "https://www.city.suginami.tokyo.jp/kugikai/s117/26682.html",
            "meeting_date": "2026-05-26", "questioner": "テスト議員", "agenda_heading": title,
            "question": speech("テスト議員", q, "対応を伺います。"),
            "answer": speech("テスト部長", a, "現在の対応を説明します。")}


class MinutesFlow(unittest.TestCase):
    def test_requires_exact_question_and_answer_links(self):
        data = source("子育て支援", 1, 2)
        titles = verified_topics({"topics": [data]})
        self.assertEqual(titles[0]["title"], "子育て支援")
        self.assertEqual(len(titles[0]["sources"]), 3)
        data["answer"]["url"] = "https://suginami.gijiroku.com/voices/voices/g08v_search.asp"
        with self.assertRaisesRegex(ValueError, "直接リンク"):
            verified_topics({"topics": [data]})

    def test_renders_with_text_sources_and_requires_both_review_checks(self):
        def short_audio(text, path, engine):
            with wave.open(str(path), "wb") as audio:
                audio.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                audio.writeframes(b"\x01\0" * 24000)

        primary = source("子育て相談", 1, 2)
        topics = verified_topics({"topics": [primary, source("公園整備", 3, 4)]})
        with tempfile.TemporaryDirectory() as directory:
            local = Path(directory)
            database, production, _, _ = locations(local)
            queue = local / "topics.json"
            write_json(queue, {"topics": topics})
            with ledger(database) as db:
                now = datetime(2026, 12, 18, 9, 30, tzinfo=JST)
                experiment = register(db, now, queue, local/"references", proposal={
                    "cycle_date": "2026-12-18", "metric": "hook_skip_rate",
                    "hypothesis": "問いかけで冒頭の離脱率が下がる。",
                    "rationale": "リンク先の答弁への関心を促す。",
                    "change": {"kind": "script", "variable": "hook_question", "label": "冒頭字幕の文型",
                               "from": "議題名", "to": "疑問文", "scene": "hook", "field": "caption",
                               "instruction": "冒頭字幕を疑問文にする。"},
                })
                plan = instructions(db, experiment["experiment_id"])[0]
            plan_id = plan["plan_id"]
            script = local / "script.json"
            scenes = [{"kind": kind, "title": title, "audio": title, "caption": title,
                       "diagram": [{"icon": "person", "label": title}]}
                      for kind, title in zip(("hook", "question", "explanation", "answer"),
                                             ("どこで相談できる？", "議員の質問", "説明", "区の答弁"))]
            write_json(script, {"title": "子育て相談", "evidence": primary, "scenes": scenes})
            with patch("instagram_run.narration", short_audio):
                artifact = minutes_candidate(local, plan_id, script, "production", None, "gemini")
            self.assertEqual(artifact["source_mode"], MODE)
            folder = production / plan_id
            saved = json.loads((folder/"video-plan.json").read_text())
            self.assertNotIn("cuts", saved)
            self.assertEqual(saved["source_evidence"]["answer"], primary["answer"])
            self.assertEqual(saved["treatment_evidence"],
                             {"scene": "hook", "field": "caption",
                              "applied": [{"scene_index": 0, "value": ["どこで相談できる？"]}]})
            self.assertEqual(json.loads((folder/"review-request.json").read_text())["change"], experiment["change"])
            self.assertTrue((folder/"final.mp4").stat().st_size)
            self.assertTrue((folder/"review-request.json").is_file())
            checks = dict.fromkeys(("official_facts", "treatment", "playback"), True)
            with ledger(database) as db:
                report = artifact | {"reviewer": "independent", "notes": "照合済み", "checks": checks}
                with self.assertRaisesRegex(ValueError, "両方"):
                    review(db, plan_id, production, report)
                checks.update(question_notice=True, official_minutes=True)
                self.assertEqual(review(db, plan_id, production, report)["status"], "ready")


if __name__ == "__main__":
    unittest.main()
