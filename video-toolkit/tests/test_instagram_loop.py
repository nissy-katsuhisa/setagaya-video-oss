"""Exercise the Cloud improvement loop with private temporary state and synthetic metrics."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256 as digest
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from instagram_d1 import D1, observations
from instagram_ledger import baseline, bind, comparison, evaluate, ledger, sync
from instagram_loop import parser, run, state_report
from instagram_planning import InvalidHypothesis, instructions, register
from instagram_production import apply_treatment, review, sha256
from instagram_reference import production_story
from instagram_sites import SITE, export_sites

NOW = datetime(2026, 12, 6, 1, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
MEDIA = "294937371435978810123"


def data(media_id, published, hour, skip=40, reach=200, source="instagram_graph"):
    return {"media_id": media_id, "published_at": published.isoformat(),
            "observed_at": (published + hour * HOUR).isoformat(),
            "source": source, "title": f"議題 {media_id}", "hook_skip_rate": skip,
            "reach": reach, "distribution": "organic"}


class ImprovementLoop(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        self.folder = Path(resources.enter_context(tempfile.TemporaryDirectory()))
        self.db_path = self.folder / "social.sqlite3"
        self.db = resources.enter_context(ledger(self.db_path))
        self.topics = self.folder / "topics.json"
        self.references = self.folder / "reel-analysis"
        self.topics.write_text(json.dumps({"topics": [
            {"topic_id": f"topic-{i}", "title": f"議題{i}",
             "sources": [f"https://suginami.gijiroku.com/voices/example?id={i}"]}
            for i in range(1, 9)
        ]}))
        self.site = self.folder / "site"
        (self.site / ".openai").mkdir(parents=True)
        (self.site / "dist").mkdir()
        (self.site / ".openai" / "hosting.json").write_text(
            json.dumps({"project_id": SITE, "static": {"directory": "dist"}}))

    def register(self, when=NOW):
        return register(self.db, when, self.topics, self.references)

    def count(self, table):
        return self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def test_d1_query_scope_read_only_and_repeated_sync(self):
        with sqlite3.connect(":memory:") as d1:
            d1.row_factory = sqlite3.Row
            d1.executescript("""
                CREATE TABLE posts (id INTEGER, platform TEXT, username TEXT, media_id TEXT,
                                    published_at TEXT, published_at_source TEXT, media_product_type TEXT);
                CREATE TABLE metric_snapshots (id INTEGER, post_id INTEGER, source TEXT, observed_at TEXT);
                CREATE TABLE instagram_reel_metrics (snapshot_id INTEGER, hook_skip_rate REAL, reach INTEGER);
                """)
            for i, (account, stamp_source, kind) in enumerate([
                ("marumie_suginamikugikai", "instagram_graph_api", "REELS"),
                ("someone_else", "instagram_graph_api", "REELS"),
                ("marumie_suginamikugikai", "automation_completed_at", "REELS"),
                ("marumie_suginamikugikai", "instagram_graph_api", "FEED"),
            ]):
                published = NOW - 7 * DAY
                d1.execute("INSERT INTO posts VALUES (?, 'instagram', ?, ?, ?, ?, ?)",
                           (i, account, MEDIA + str(i), published.isoformat(), stamp_source, kind))
                d1.execute("INSERT INTO metric_snapshots VALUES (?, ?, ?, ?)",
                           (i, i, "graph", (published + 24 * HOUR).isoformat()))
                d1.execute("INSERT INTO instagram_reel_metrics VALUES (?, 0, 70)", (i,))
            class Client:
                def query(self, sql):
                    return [dict(row) for row in d1.execute(sql)]

            with patch("instagram_loop.D1", return_value=Client()):
                args = parser().parse_args(["baseline", "--d1-api"])
                first = run(self.db, args, NOW)
                self.assertEqual(first, run(self.db, args, NOW))
            self.assertEqual(first["sync"], {"posts": 1, "snapshots": 1})
            self.assertEqual(self.count("metric_snapshots"), 1)
            self.assertEqual(self.count("instagram_reel_metrics"), 1)
            self.assertEqual(self.count("experiments"), 0)
            self.assertEqual(self.db.execute("SELECT platform_post_id FROM posts").fetchone()[0], MEDIA + "0")
            self.assertEqual(first["metrics"]["hook_skip_rate"]["24h"], 1)
            self.assertEqual(first["metrics"]["suginami_reach"]["24h"], 0)

    def test_first_valid_sample_windows_and_same_source(self):
        published = NOW - 10 * DAY
        rows = [data("valid", published, hour, skip) for hour, skip in
                [(23.99, 99), (24, None), (24.25, 0), (27, 7), (28, 98), (72, 11), (75, 22), (76, 99)]]
        rows += [data("cross-source", published, 24), data("cross-source", published, 72, source="other")]
        rows += [data("one-late", published, 28), data("one-late", published, 76)]
        rows += [data("too-old", NOW - 60 * DAY - timedelta(microseconds=1), hour) for hour in (24, 72)]
        sync(self.db, rows)
        summary, cohorts = baseline(self.db, NOW)
        self.assertEqual(summary["hook_skip_rate"]["both"], 1)
        self.assertEqual(summary["suginami_reach"]["both"], 0)
        checks = cohorts["hook_skip_rate", "instagram_graph"][0]["checkpoints"]
        self.assertEqual(checks["24"]["value"], 0)
        self.assertEqual(checks["72"]["value"], 11)

    def test_hypothesis_uses_content_from_confirmed_publications_and_same_source(self):
        published = NOW - 7 * DAY
        profile = {"audience": "保護者", "opening_line": "学校で困ったら？",
                   "answer_at_s": 7.5, "takeaway": "相談先が分かる"}
        video_hash = "a" * 64
        publishing = self.folder / "publishing"
        for media_id in ("1234", "5678", "9012"):
            folder = publishing / "standalone-publications" / media_id
            folder.mkdir(parents=True)
            receipt = json.dumps({"status": "published", "media_id": media_id, "video_sha256": video_hash}).encode()
            (folder / "published.json").write_bytes(receipt)
            (folder / "content-profile.json").write_text(json.dumps({
                "media_id": media_id, "receipt_sha256": digest(receipt).hexdigest() if media_id != "9012" else "b" * 64,
                "video_sha256": video_hash, "duration_seconds": 20, "title": "公式会議録の要点",
                "content_profile": profile,
            }))
        sync(self.db, [data("1234", published, 24, skip=0, reach=None),
                       data("1234", published, 72, reach=None, source="different"),
                       data("5678", published, 24, skip=None, reach=None),
                       data("5678", published, 72, skip=19, reach=None),
                       data("9012", published, 24, reach=None), data("9012", published, 72, reach=None)])
        result = register(self.db, NOW, self.topics, self.references, require_proposal=True, publishing=publishing)
        self.assertEqual(result["status"], "waiting_for_hypothesis")
        examples = {example["media_id"]: example for example in result["context"]["content_examples"]}
        self.assertEqual(examples.keys(), {"1234", "5678"})
        self.assertEqual(examples["1234"]["content"], profile)
        self.assertEqual({k: v["value"] for k, v in examples["1234"]["checkpoints"].items()}, {"24": 0})
        self.assertEqual({k: v["value"] for k, v in examples["5678"]["checkpoints"].items()}, {"72": 19})

    def test_worker_schema_uses_graph_identity_and_matching_snapshot_keys(self):
        with sqlite3.connect(":memory:") as d1:
            d1.row_factory = sqlite3.Row
            d1.executescript("""
                CREATE TABLE accounts (id TEXT, username TEXT);
                CREATE TABLE posts (id INTEGER, account_id TEXT, platform_post_id TEXT,
                                    published_at TEXT, permalink TEXT, caption TEXT);
                CREATE TABLE instagram_media (media_id TEXT, post_id INTEGER);
                CREATE TABLE instagram_content (account_id TEXT, media_id TEXT, product_type TEXT,
                                                published_at TEXT, permalink TEXT, caption TEXT);
                CREATE TABLE metric_snapshots (post_id INTEGER, observed_at TEXT, source TEXT, reach INTEGER);
                CREATE TABLE instagram_reel_metrics (post_id INTEGER, observed_at TEXT, source TEXT, reels_skip_rate REAL);
                INSERT INTO accounts VALUES ('target', 'marumie_suginamikugikai'), ('other', 'another_account');
                """)
            published = NOW - 7 * DAY
            d1.execute("INSERT INTO posts VALUES (1,'target','previous-id',?,NULL,NULL)",
                       ((published + HOUR).isoformat(),))
            d1.execute("INSERT INTO instagram_media VALUES (?, 1)", (MEDIA,))
            d1.executemany("INSERT INTO instagram_content VALUES (?,?,?,?,NULL,NULL)", [
                ("target", MEDIA, "REELS", published.isoformat()),
                ("target", "unmeasured", "REELS", published.isoformat()),
                ("target", "feed", "FEED", published.isoformat()),
                ("other", "other-reel", "REELS", published.isoformat()),
            ])
            for hour in (24, 72):
                observed = (published + hour * HOUR).isoformat()
                d1.execute("INSERT INTO metric_snapshots VALUES (1,?,'meta_graph',100)", (observed,))
                d1.execute("INSERT INTO metric_snapshots VALUES (1,?,'alternate',200)", (observed,))
                d1.execute("INSERT INTO instagram_reel_metrics VALUES (1,?,'meta_graph',20)", (observed,))

            class Client:
                def query(self, sql):
                    return [dict(row) for row in d1.execute(sql)]

            received = list(observations(Client()))
            self.assertEqual({row["media_id"] for row in received}, {MEDIA, "unmeasured"})
            self.assertEqual(sync(self.db, received), {"posts": 2, "snapshots": 4})
            summary, cohorts = baseline(self.db, NOW)
            self.assertEqual(summary["hook_skip_rate"]["by_source"]["meta_graph"]["both"], 1)
            self.assertEqual(summary["hook_skip_rate"]["by_source"]["alternate"]["both"], 0)
            self.assertEqual(summary["reach"]["by_source"]["alternate"]["both"], 1)
            self.assertEqual(summary["suginami_reach"]["both"], 0)
            measurement = cohorts["hook_skip_rate", "meta_graph"][0]
            self.assertEqual(measurement["media_id"], MEDIA)
            self.assertEqual(measurement["checkpoints"]["24"]["value"], 20)

    def test_reference_and_same_change_are_in_both_plans(self):
        path = self.references / "saved" / "analysis.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"url": "https://www.instagram.com/reel/DgPUwGRBlMg/",
                                    "views": 9000,
                                    "observations": [{"variable": "hook_caption_color", "start_s": .4,
                                                      "observation": "黄色い字幕"}]}, ensure_ascii=False))
        created = self.register()
        self.assertEqual(created["change"]["variable"], "hook_caption_color")
        self.assertEqual(created["reference"]["start_s"], .4)
        self.assertNotIn("views", created["reference"])
        plans = instructions(self.db, created["experiment_id"])
        self.assertEqual([p["planned_date"] for p in plans], ["2026-12-06", "2026-12-07"])
        self.assertNotEqual(plans[0]["topic_id"], plans[1]["topic_id"])
        for plan in plans:
            prepared = apply_treatment({"caption_style": {"body_caption_scale": 100}}, plan)
            self.assertEqual(prepared["caption_style"], {"hook_caption_color": "yellow"})
            self.assertEqual(prepared["instagram_experiment"]["reference"], created["reference"])
        self.assertEqual(self.register()["status"], "already_registered")
        self.assertEqual(self.register(NOW + DAY)["status"], "not_due")
        self.assertEqual(self.count("plans"), 2)

    def test_cloud_hypothesis_waits_for_model_and_registers_a_new_caption_value(self):
        def propose(**options):
            return register(self.db, NOW, self.topics, self.references, require_proposal=True, **options)

        reference = self.references / "saved" / "analysis.json"
        reference.parent.mkdir(parents=True)
        url = "https://www.instagram.com/reel/Fixture/"
        hook_analysis = {
            "cue": {"at_s": 0, "observation": "生活場面の問い"},
            "payoff": {"at_s": 4, "observation": "区の対応"},
            "viewer_question": "この条件に当てはまるとどうなるか？",
            "why_keep_watching": "身近な例の結末が気になる可能性がある。",
            "transferable_pattern": "個別場面で疑問を提示し、実際の条件を明かす。",
            "alternatives": [], "evidence": [],
        }
        reference.write_text(json.dumps({"url": url, "hook_analysis": hook_analysis, "structure": {
            "duration_s": 20, "visual_changes_s": [4, 10],
            "beats": [{"role": "hook", "start_s": 0, "end_s": 4, "summary": "生活場面の問い"},
                      {"role": "answer", "start_s": 4, "end_s": 10, "summary": "区の対応"},
                      {"role": "evidence", "start_s": 10, "end_s": 20, "summary": "出典と条件"}],
        }}))
        waiting = propose()
        self.assertEqual(waiting["status"], "waiting_for_hypothesis")
        self.assertEqual(len(waiting["context"]["topics"]), 2)
        structures = waiting["context"]["reference_structures"]
        self.assertEqual(structures[0]["first_answer_s"], 4)
        self.assertEqual(structures[0]["hook_analysis"], hook_analysis)
        self.assertEqual(self.count("experiments"), 0)
        proposal = {"cycle_date": waiting["date"], "metric": waiting["context"]["metric"],
                    "hypothesis": "大きい冒頭字幕で離脱率が下がる。",
                    "rationale": "短い表示時間に読み始めやすくする。",
                    "change": {"kind": "caption", "variable": "hook_caption_scale", "label": "冒頭字幕サイズ",
                               "from": "100%", "to": "300%"}}
        with self.assertRaises(InvalidHypothesis):
            propose(proposal=proposal)
        self.assertEqual(self.count("experiments"), 0)
        proposal["change"]["to"] = "115%"
        created = propose(proposal=proposal)
        self.assertEqual(created["rationale"]["change_reason"], proposal["rationale"])
        plans = instructions(self.db, created["experiment_id"])
        reference.unlink()
        for plan in instructions(self.db, created["experiment_id"]):
            self.assertEqual(plan["reference_structures"], structures)
        storyboard = {
            "reference_url": url, "target_s": 30, "rationale": "条件と数字をそれぞれ説明するため",
            "beats": [{"role": beat["role"], "summary": beat["summary"], "seconds": 10}
                      for beat in structures[0]["beats"]],
        }
        self.assertEqual(production_story(storyboard, structures), storyboard)
        with self.assertRaisesRegex(ValueError, "目標尺"):
            production_story(storyboard | {"target_s": 21}, structures)
        self.assertEqual([apply_treatment({}, plan)["caption_style"] for plan in plans],
                         [{"hook_caption_scale": 115}] * 2)
        self.assertEqual(propose(proposal=proposal)["status"], "already_registered")
        self.assertEqual(self.count("plans"), 2)
        self.db.execute("UPDATE plans SET planned_date='2026-12-08' WHERE slot=2")
        next_cycle = register(self.db, NOW + 2 * DAY, self.topics, self.references, require_proposal=True)
        self.assertEqual(next_cycle, {"status": "slot_reserved", "dates": ["2026-12-08"]})

    def test_daily_planning_keeps_existing_reservations_and_fills_the_next_free_day(self):
        self.register()
        reserved = register(self.db, NOW + DAY, self.topics, self.references, daily=True, require_proposal=True)
        self.assertEqual(reserved, {"status": "slot_reserved", "dates": ["2026-12-07"]})
        template = json.loads(self.topics.read_text())["topics"][0]
        for offset, day in ((2, "2026-12-08"), (3, "2026-12-09")):
            self.topics.write_text(json.dumps({"topics": [template | {"topic_id": "daily-" + day}]}))
            now = NOW + offset * DAY
            pending = register(self.db, now, self.topics, self.references, daily=True, require_proposal=True)
            self.assertEqual(pending["status"], "waiting_for_hypothesis")
            self.assertEqual(len(pending["context"]["topics"]), 1)
            proposal = {
                "cycle_date": day, "metric": pending["context"]["metric"], "hypothesis": "冒頭の説明を読みやすくする",
                "rationale": "視聴時に読める時間を確保する",
                "change": {"kind": "caption", "variable": "hook_caption_scale", "label": "冒頭字幕",
                           "from": "100%", "to": "110%"},
            }
            first = register(self.db, now, self.topics, self.references, daily=True, proposal=proposal)
            self.assertEqual(first["status"], "registered")
            plans = instructions(self.db, first["experiment_id"])
            self.assertEqual([plan["planned_date"] for plan in plans], [day])
            self.assertEqual(plans[0]["policy"]["posts_per_experiment"], 1)
            self.assertEqual(register(self.db, now, self.topics, self.references, daily=True)["status"],
                             "already_registered")
        self.assertEqual(self.count("plans"), 4)

    def test_new_reference_intakes_are_first_in_hypothesis_and_story_inputs(self):
        urls = {}
        for index, label in enumerate(("z", "y", "x", "a")):
            path = self.references / label / "analysis.json"
            path.parent.mkdir(parents=True)
            url = f"https://www.instagram.com/reel/{label}/"
            urls[label] = url
            path.write_text(json.dumps({
                "url": url, "received_at": f"2026-12-0{index + 1}T00:00:00+00:00",
                "focus": "初めて答えが出る秒数",
                "observations": [{"start_s": 0, "observation": label}],
                "structure": {"duration_s": 20, "beats": [
                    {"role": "hook", "start_s": 0, "end_s": 20, "summary": "冒頭の構図"},
                ]},
            }))
        waiting = register(self.db, NOW, self.topics, self.references, require_proposal=True, daily=True)
        context = waiting["context"]
        self.assertEqual([item["url"] for item in context["references"]], [urls[label] for label in "axyz"])
        self.assertEqual([item["url"] for item in context["reference_structures"]], [urls[label] for label in "axy"])
        self.assertEqual(context["reference_structures"][0]["focus"], "初めて答えが出る秒数")
        self.assertNotIn("hook_analysis", context["reference_structures"][0])

    def test_daily_planner_leaves_a_confirmed_publication_slot_occupied(self):
        sync(self.db, [data(MEDIA, NOW, 1)])
        result = register(self.db, NOW + HOUR, self.topics, self.references, daily=True)
        self.assertEqual(result, {"status": "slot_reserved", "dates": ["2026-12-06"], "publication_occupied": True})
        self.assertEqual(self.count("plans"), 0)

    def test_daily_comparison_records_direction_without_declaring_a_result(self):
        def examples(*numbers):
            return [{"checkpoints": {"24": {"value": value}}} for value in numbers]

        result = comparison(examples(120), examples(90, 110), "24", "reach", .1, expected=1)
        self.assertEqual(result["difference"], 20)
        self.assertEqual(result["verdict"], "observed")
        self.assertEqual(result["direction"], "favorable")
        self.assertIsNone(comparison(examples(120), examples(100), "24", "reach", .1, expected=1))
        self.assertIsNone(comparison(examples(120), examples(90, 110), "24", "reach", .1))

    def test_legacy_cycle_keeps_its_existing_publication_dates(self):
        self.register()
        # Simulate a second batch created by the previous three-day schedule.
        older = self.db.execute("SELECT * FROM experiments ORDER BY cycle_date LIMIT 1").fetchone()
        legacy = "suginami-2026-12-09"
        self.db.execute("""
            INSERT INTO experiments
            SELECT ?, account_username, '2026-12-09', created_at, metric, source, threshold,
                   hypothesis, change_json, reference_json, rationale_json, baseline_json, policy_json
            FROM experiments WHERE id=?
            """, (legacy, older["id"]))
        self.db.execute("""
            INSERT INTO plans (id, experiment_id, slot, planned_date, topic_id, title, sources_json, status)
            SELECT ?, ?, 2, '2026-12-10', 'legacy-topic', title, sources_json, status
            FROM plans WHERE experiment_id=? AND slot=2
            """, (legacy + "-2", legacy, older["id"]))

        anchor = NOW.date()
        blocked = register(self.db, NOW + 4 * DAY, self.topics, self.references, anchor)
        self.assertEqual(blocked["status"], "not_due")
        queued = register(self.db, NOW + 5 * DAY, self.topics, self.references, anchor)
        self.assertEqual(queued["status"], "registered")
        self.assertEqual([plan["planned_date"] for plan in instructions(self.db, queued["experiment_id"])],
                         ["2026-12-11", "2026-12-12"])

    def test_missing_stays_inconclusive_and_following_cycle_runs(self):
        sync(self.db, [data("only-history", NOW - 7 * DAY, hour) for hour in (24, 72)])
        experiment = self.register()
        publish = NOW + HOUR
        first, second = instructions(self.db, experiment["experiment_id"])
        sync(self.db, [data("first", publish, 24, 10)])
        bind(self.db, first["plan_id"], "first", NOW + 2 * DAY)
        bind(self.db, first["plan_id"], "first", NOW + 2 * DAY)
        with self.assertRaises(ValueError):
            bind(self.db, second["plan_id"], "first", NOW + 2 * DAY)
        [result] = evaluate(self.db, NOW + 2 * DAY)
        self.assertEqual(result["verdict"], "inconclusive")
        self.assertEqual(result["posts"][0]["checkpoints"]["24"]["value"], 10)
        self.assertEqual(result["posts"][1]["checkpoints"], {})
        self.assertEqual(self.register(NOW + 2 * DAY)["status"], "registered")
        upcoming = self.db.execute("SELECT planned_date FROM plans ORDER BY planned_date").fetchall()
        self.assertEqual([row["planned_date"] for row in upcoming],
                         ["2026-12-06", "2026-12-07", "2026-12-08", "2026-12-09"])
        self.assertEqual(self.count("plans"), 4)
        self.assertEqual(self.count("experiment_posts"), 1)

    def test_evidence_is_frozen_and_evaluation_informs_next_hypothesis(self):
        published = NOW - 8 * DAY
        sync(self.db, [data(f"history-{i}", published + i * HOUR, hour) for i in range(8) for hour in (24, 72)])
        first = self.register()
        self.assertEqual(first["baseline_count"], 6)
        self.assertEqual(first["change"]["variable"], "hook_caption_scale")
        sync(self.db, [data("newly-imported-history", NOW - 5 * DAY, hour, 99) for hour in (24, 72)])
        planned = instructions(self.db, first["experiment_id"])
        for i, plan in enumerate(planned):
            pub = NOW + (i + 1) * HOUR
            sync(self.db, [data(f"trial-{i}", pub, hour, 48 + 2 * i) for hour in (24, 72)])
            bind(self.db, plan["plan_id"], f"trial-{i}", NOW + DAY)
        [record] = evaluate(self.db, NOW + 74 * HOUR)
        self.assertEqual(record["comparisons"]["24"]["difference"], 9)
        self.assertEqual(record["comparisons"]["72"]["difference"], 9)
        self.assertEqual(record["verdict"], "unfavorable")
        self.assertEqual(record["posts"][0]["published_at"], (NOW + HOUR).isoformat(timespec="microseconds"))
        self.assertNotIn("newly-imported-history", [post["media_id"] for post in record["baseline"]])
        self.assertIn("observed_at", record["baseline"][0]["checkpoints"]["24"])
        dest = self.site / "dist" / "hypotheses.json"
        dest.write_text('{"hypotheses":[{"date":"2026-12-01","status":"legacy"}]}')
        self.assertTrue(export_sites(self.db, self.site)["changed"])
        self.assertFalse(export_sites(self.db, self.site)["changed"])
        cards = json.loads(dest.read_text())["hypotheses"]
        self.assertEqual(cards[0]["result"]["comparisons"]["24"]["difference"], 9)
        self.assertEqual(cards[0]["posts"][0]["checkpoints"]["72"], 48)
        self.assertEqual(cards[1]["status"], "legacy")
        following = self.register(NOW + 4 * DAY)
        self.assertEqual(following["rationale"]["previous_feedback"]["experiment_id"], first["experiment_id"])
        self.assertEqual(following["rationale"]["previous_feedback"]["verdict"], "unfavorable")
        self.assertNotEqual(following["change"]["variable"], first["change"]["variable"])

    def test_independent_review_is_bound_to_both_artifacts(self):
        experiment = self.register()
        plan = instructions(self.db, experiment["experiment_id"])[0]
        plan_id = plan["plan_id"]
        folder = self.folder / plan_id
        folder.mkdir()
        (folder / "video-plan.json").write_text("{}")
        (folder / "final.mp4").write_bytes(b"rendered")
        artifact = {"plan": "video-plan.json", "video": "final.mp4", "producer": "producer",
                    "plan_sha256": sha256(folder / "video-plan.json"), "video_sha256": sha256(folder / "final.mp4")}
        self.db.execute("UPDATE plans SET status='review', artifact_json=? WHERE id=?",
                        (json.dumps(artifact), plan_id))
        report = artifact | {"reviewer": "producer", "notes": "再生して照合",
                             "checks": dict.fromkeys(("official_facts", "treatment", "playback"), True)}
        with self.assertRaises(ValueError):
            review(self.db, plan_id, self.folder, report)
        report["reviewer"] = "independent-reviewer"
        with self.assertRaises(ValueError):
            review(self.db, plan_id, self.folder, report | {"video_sha256": "incorrect"})
        self.assertEqual(review(self.db, plan_id, self.folder, report)["status"], "ready")

    def test_cycle_links_publication_exports_and_keeps_evaluating_without_new_topics(self):
        experiment = self.register()
        first = instructions(self.db, experiment["experiment_id"])[0]
        publication = self.folder / "receipts"
        publication.mkdir()
        (publication / "first.json").write_text(json.dumps({
            "plan_id": first["plan_id"], "permalink": "https://instagram.com/reel/example/?igsh=foo",
        }))
        published = NOW + HOUR
        row = data(MEDIA, published, 24, 32) | {"permalink": "https://www.instagram.com/reel/example/"}
        args = parser().parse_args(["cycle", "--d1-api", "--topics", str(self.folder / "missing.json"),
                                    "--site-checkout", str(self.site), "--receipts", str(publication)])
        with patch("instagram_loop.sync_from_d1", side_effect=lambda db, _: sync(db, [row])):
            result = run(self.db, args, NOW + 2 * DAY)
            again = run(self.db, args, NOW + 2 * DAY)
        self.assertEqual(result["planning"]["status"], "waiting_for_topics")
        self.assertEqual(result["publication_receipts_pending"], [])
        self.assertTrue(result["sites"]["changed"])
        self.assertFalse(again["sites"]["changed"])
        self.assertEqual(self.count("experiment_posts"), 1)
        cards = json.loads((self.site / "dist" / "hypotheses.json").read_text())["hypotheses"]
        self.assertEqual(cards[0]["posts"][0]["checkpoints"], {"24": 32})
        self.assertEqual(cards[0]["result"]["verdict"], "inconclusive")

    def test_missing_cloud_secrets_and_state_does_not_create_db(self):
        args = parser().parse_args(["--db", str(self.folder / "missing.sqlite3"), "state"])
        with self.assertRaises(ValueError):
            state_report(args)
        self.assertFalse(args.db.exists())
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(ValueError, "CLOUDFLARE_API_TOKEN"):
                D1(parser().parse_args(["baseline", "--d1-api"]))


if __name__ == "__main__":
    unittest.main()
