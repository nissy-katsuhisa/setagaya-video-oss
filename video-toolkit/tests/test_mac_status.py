import contextlib
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from instagram_cloud import STAMP
import instagram_mac_status as mac
import instagram_run

PLAN = "suginami-2026-12-24-1"
JOB = "12345678-1234-4123-a123-123456789abc"
REV = '"' + "a"*32 + '"'


class MacStatus(unittest.TestCase):
    def lookup(self, *, changed=False, corrupt=False, **changes):
        data = json.dumps(dict({"job_id": JOB, "status": "result_unknown",
                               "requested_model": mac.OPUS, "output_received": False,
                               "input_sha256": "f"*64, "note": "PRIVATE"}, **changes)).encode()
        digest = hashlib.sha256(data).hexdigest()
        manifest = {"files": {mac.key(PLAN): {"sha256": digest, "size": len(data), "chunks": [digest]}}}
        out = io.StringIO()
        with (patch("sys.argv", ["status", "--secret-stdin", PLAN, "--job-id", JOB]),
              patch("sys.stdin", io.StringIO("PRIVATE")), contextlib.redirect_stdout(out),
              patch.object(mac, "Storage") as storage, self.assertRaises(SystemExit) as exit_code):
            store = storage.return_value
            store.state.side_effect = [(manifest, REV), (manifest, "different" if changed else REV)]
            store.blob.return_value = data[::-1] if corrupt else data
            mac.main()
        self.assertEqual(exit_code.exception.code, 2)
        self.assertNotIn("PRIVATE", out.getvalue())
        self.assertTrue(all(call[0] in {"state", "blob"} for call in store.method_calls))
        result = json.loads(out.getvalue())
        self.assertFalse(result["retry_allowed"] or result["completed"])
        return result["status"]

    def test_lookup(self):
        self.assertEqual(self.lookup(), "lookup_only")

    def test_race(self):
        self.assertEqual(self.lookup(changed=True), "unverified")

    def test_corrupt(self):
        self.assertEqual(self.lookup(corrupt=True), "unverified")

    def test_wrong_record(self):
        for change in (dict(job_id=JOB[::-1]), dict(status="completed"), dict(input_sha256="PRIVATE"),
                       dict(output_received=True), dict(requested_model="other")):
            with self.subTest(change=change):
                self.assertEqual(self.lookup(**change), "unverified")

    def test_cloud_cli_blocked_before_side_effects(self):
        for source in ("local", "stamp", "remote", "symlink"):
            with self.subTest(source=source), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / mac.key(PLAN)
                path.parent.mkdir(parents=True)
                manifest = {"files": {mac.key(PLAN): {}}}
                if source == "local":
                    path.write_text("PRIVATE")
                elif source == "symlink":
                    path.symlink_to("missing")
                elif source == "stamp":
                    (root / STAMP).write_text(json.dumps(manifest))
                args = ["run", "--local", tmp, "--secret-stdin", "cloud-opus", PLAN, "--windows",
                        "connection_error", "--mac", "unavailable", "--three", tmp]
                out = io.StringIO()
                with (patch("sys.argv", args), patch("sys.stdin", io.StringIO("PRIVATE")),
                      patch("instagram_run.Storage") as storage, patch("suginami_cloud_opus.ledger") as ledger,
                      patch("suginami_cloud_opus.require_unpublished"), patch("suginami_cloud_opus.datetime") as clock,
                      patch("suginami_cloud_opus.selected_plan", return_value={
                          "topic_id": "minutes-example", "planned_date": "2026-12-24"}),
                      patch("suginami_cloud_opus.save") as save, patch("suginami_cloud_opus.generate_scene") as gen,
                      patch("suginami_cloud_opus.notify_cloud_opus") as notice,
                      patch("suginami_cloud_opus.cloud_executable") as exe,
                      contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()),
                      self.assertRaises(SystemExit) as exit_code):
                    storage.return_value.state.return_value = (manifest if source == "remote" else {"files": {}}, REV)
                    clock.now.return_value = datetime(2026, 12, 24)
                    ledger.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = ("production",)
                    instagram_run.main()
                self.assertEqual(exit_code.exception.code, 2)
                self.assertEqual(json.loads(out.getvalue())["status"], "mac_attempt_requires_lookup")
                for action in (save, gen, notice, exe):
                    action.assert_not_called()
