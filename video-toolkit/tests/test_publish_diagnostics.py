import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from unittest.mock import patch
from urllib.error import HTTPError

import instagram_publish as p
from test_instagram_cloud import MemoryStore

DAY = "2026-12-25"
PLAN = "suginami-" + DAY + "-1"
CID = "123456789012345"
MID = "123456789012346"
CREATE = dict(id=CID, uri="https://rupload.facebook.com/ig-api-upload/" + CID)
READY = [CREATE, dict(success=True), dict(status_code="FINISHED")]
ROW = dict(id=MID, caption="PRIVATE", media_product_type="REELS",
           timestamp=DAY + "T09:10:00+00:00", permalink="https://www.instagram.com/reel/example/")


class Diagnostics(unittest.TestCase):
    def setUp(self):
        self.store = MemoryStore()
        self.store.store_state({"files": {}, "version": 1}, None)

    def test_quality_hold_uses_supported_ig_finish_status(self):
        hold = dict(status="quality_criteria_updated", plan_id=PLAN, day=DAY,
                    changed_keys=["plain_opening"])
        result = p.publishing_result(hold)
        self.assertEqual(result, dict(status="reconciliation_checked", plan_id=PLAN,
                                      day=DAY, blocked=hold))
        pending = dict(status="reconciliation_checked", blocked=hold, pending=1, confirmed=0, day=DAY)
        self.assertEqual(p.publishing_result(pending), pending | {"plan_id": PLAN})
        for status in ("published", "already_published", "no_reviewed_reel", "daily_slot_used",
                       "awaiting_reconciliation", "reconciliation_checked"):
            self.assertEqual(p.publishing_result({"status": status}), {"status": status})

    def record(self):
        meta, = self.store.manifest["files"].values()
        return json.loads(self.store.blob(meta["sha256"]))

    def invoke(self, responses, *, failed=False, rows=()):
        err, out = io.StringIO(), io.StringIO()
        args = ["--v2-only", "--from-date", "2026-12-12"]
        with (patch.object(p, "Storage", return_value=self.store),
              patch.object(p, "datetime", wraps=datetime) as clock,
              patch.object(p, "candidate", return_value=(PLAN, "PRIVATE", b"PRIVATE")) as candidate,
              patch.object(p.Instagram, "check", return_value=True),
              patch.object(p.Instagram, "rows", return_value=rows),
              patch.object(p, "build_opener") as opener,
              patch.object(p, "sleep"),
              patch.dict(p.os.environ, {"INSTAGRAM_PUBLISH_ACCESS_TOKEN": "PRIVATE"}, clear=True),
              patch.object(p.sys, "stdin", io.StringIO("PRIVATE")),
              patch.object(p.sys, "argv", ["instagram_publish.py", *args]),
              redirect_stderr(err), redirect_stdout(out)):
            clock.now.return_value = datetime(2026, 12, 25, 18, 6, tzinfo=p.JST)
            send = opener.return_value.open
            queue = iter(responses)

            def request(req, **kwargs):
                if req.host == "rupload.facebook.com":
                    self.assertEqual(self.record()["container_id"], CID)
                elif req.full_url.endswith("/media_publish"):
                    self.assertEqual(self.record()["certainty"], "unknown")
                reply = next(queue)
                if isinstance(reply, Exception):
                    raise reply
                return io.BytesIO(json.dumps(reply).encode())

            send.side_effect = request
            if failed:
                with self.assertRaises(SystemExit) as failure:
                    p.main()
                self.assertEqual(failure.exception.code, 1)
            else:
                p.main()
            self.assertTrue(candidate.call_args.kwargs["v2_only"])
            self.assertNotIn("PRIVATE", err.getvalue() + out.getvalue() + str(self.store.blobs))
            self.assertEqual(send.call_count, len(responses))
            return err.getvalue() if failed else json.loads(out.getvalue())

    def replay(self):
        rev = self.store.revision
        self.assertEqual(self.invoke([])["status"], "awaiting_reconciliation")
        self.assertEqual(self.store.revision, rev)

    def test_http(self):
        error = HTTPError("fake", 400, "PRIVATE", {}, io.BytesIO(
            b'{"error":{"code":100,"error_subcode":42,"message":"PRIVATE"}}'))
        self.assertIn("HTTP 400 / Graph 100 / subcode 42", self.invoke([error], failed=True))
        self.assertEqual(self.record()["failure"], dict(kind="http", http=400, graph=100, subcode=42))
        self.replay()

    def test_upload_disconnect(self):
        self.invoke([CREATE, TimeoutError("PRIVATE")], failed=True)
        r = self.record()
        self.assertEqual((r["container_id"], r["stage"], r["certainty"], r["failure"]["kind"]),
                         (CID, "upload", "publish_not_sent", "transport"))
        self.replay()

    def test_processing(self):
        self.invoke(READY[:2] + [dict(status_code="ERROR")], failed=True)
        self.assertEqual(self.record()["failure"]["kind"], "ERROR")
        self.replay()

    def test_publish_disconnect(self):
        self.invoke(READY + [TimeoutError("PRIVATE")], failed=True)
        r = self.record()
        self.assertEqual((r["container_id"], r["stage"], r["certainty"]), (CID, "publish", "unknown"))
        self.replay()
        self.assertFalse(self.store.published)

    def test_missing_id(self):
        self.invoke(READY + [{}])
        self.assertEqual(self.record()["failure"]["kind"], "missing_media_id")
        self.replay()

    def test_storage_outage_stops_before_upload(self):
        save = self.store.store_state

        def fail(manifest, revision):
            if self.store.manifest["files"]:
                raise OSError("PRIVATE")
            return save(manifest, revision)

        with patch.object(self.store, "store_state", side_effect=fail):
            self.assertIn("再送禁止", self.invoke([CREATE], failed=True))
        self.assertEqual(self.record()["stage"], "create")
        self.replay()

    def test_transient_checkpoint_failure_keeps_id(self):
        save = self.store.store_state
        calls = iter([False, True, False])

        def fail_once(manifest, revision):
            if next(calls):
                raise OSError("PRIVATE")
            return save(manifest, revision)

        with patch.object(self.store, "store_state", side_effect=fail_once):
            self.invoke([CREATE], failed=True)
        self.assertEqual(self.record()["container_id"], CID)
        self.replay()

    def test_receipt_failure(self):
        with patch.object(self.store, "publication", side_effect=OSError("PRIVATE")):
            self.invoke(READY + [dict(id=MID), ROW], failed=True)
        r = self.record()
        self.assertEqual((r["stage"], r["media_id"], r["certainty"]), ("receipt", MID, "media_verified"))
        self.replay()

    def test_etag_conflict_does_not_overwrite(self):
        save = self.store.store_state

        def race(manifest, revision):
            if self.store.revision == "2":
                save(self.store.manifest | {"other": True}, revision)
            return save(manifest, revision)

        with patch.object(self.store, "store_state", side_effect=race):
            self.assertIn("再送禁止", self.invoke([CREATE], failed=True))
        self.assertTrue(self.store.manifest["other"])
        self.assertEqual(self.record()["stage"], "create")
        self.replay()

    def test_different_media_id_cannot_confirm(self):
        self.invoke(READY + [dict(id=MID)] + [TimeoutError("PRIVATE")] * 3)
        rows = [ROW | {"id": "123456789012349"}]
        self.invoke([], rows=rows, failed=True)
        self.assertFalse(self.store.published)
        self.replay()

    def test_success_cli_contract(self):
        with patch("instagram_discord.notify_published_plan", return_value={"status": "mocked"}):
            result = self.invoke(READY + [dict(id=MID), ROW, dict(is_ai_generated=True)])
        self.assertEqual((result["status"], result["media_id"]), ("published", MID))
        self.assertEqual(len(self.store.published), 1)
        self.assertEqual(self.record()["container_id"], CID)
