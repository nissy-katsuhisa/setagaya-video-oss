from datetime import datetime
from pathlib import Path
import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from instagram_ledger import JST
from instagram_run import main
from suginami_cloud_opus import ATTEMPT, INPUTS
from suginami_opus import OPUS

PLAN = "suginami-2026-12-24-1"


class Diagnostics(unittest.TestCase):
    def _failure(self, response):
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp) / "local"
            package = local / "editorial" / PLAN / "v2"
            package.mkdir(parents=True)
            for name in INPUTS:
                (package / name).write_text("{}")
            three = Path(temp) / "three.module.js"
            three.touch()
            with patch("suginami_cloud_opus.ledger") as ledger, \
                    patch("suginami_cloud_opus.selected_plan", return_value={
                        "topic_id": "minutes-example", "planned_date": "2026-12-24", "sources": [],
                    }), patch("suginami_cloud_opus.datetime") as clock, \
                    patch("suginami_cloud_opus.require_unpublished"), patch("suginami_cloud_opus.cloud_executable"), \
                    patch("suginami_cloud_opus.renderer"), patch("suginami_cloud_opus.sha256") as digest, \
                    patch("suginami_cloud_opus.evidence_sources", return_value=[]), \
                    patch("suginami_cloud_opus.save") as saved, \
                    patch("suginami_cloud_opus.notify_cloud_opus") as notice, \
                    patch("suginami_opus.cloud_executable", return_value="/fake"), \
                    patch("suginami_opus.subprocess.run", side_effect=[response]) as proc:
                from suginami_cloud_opus import THREE_SHA256

                clock.now.return_value = datetime(2026, 12, 24, 9, 30, tzinfo=JST)
                ledger.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = ("production",)
                digest.return_value = THREE_SHA256
                notice.return_value = {"status": "sent"}
                args = ["instagram_run.py", "--local", str(local), "--secret-stdin", "cloud-opus",
                        PLAN, "--windows", "connection_error", "--mac", "unavailable", "--three", str(three)]

                def invoke():
                    out, err = io.StringIO(), io.StringIO()
                    with (patch("sys.argv", args), patch("sys.stdin", io.StringIO("PRIVATE")),
                          patch.dict("os.environ", {}, clear=True), patch("instagram_run.Storage") as storage,
                          contextlib.redirect_stdout(out), contextlib.redirect_stderr(err),
                          self.assertRaises(SystemExit) as exit_code):
                        storage.return_value.state.return_value = ({"files": {}}, "v1")
                        main()
                    self.assertEqual(exit_code.exception.code, 2)
                    self.assertNotIn("PRIVATE", out.getvalue() + err.getvalue())
                    return json.loads(out.getvalue())

                result = invoke()
                self.assertEqual(result["status"], "generation_failed")
                original = (package / ATTEMPT).read_bytes()
                record = json.loads(original)
                self.assertNotIn("PRIVATE", json.dumps(record))
                self.assertEqual(record["diagnostics"], result["diagnostics"])
                self.assertTrue(invoke()["existing_attempt"])
                self.assertEqual(original, (package / ATTEMPT).read_bytes())
                receipt = package / "failed-usage" / (record["execution_id"] + ".json")
                self.assertEqual(len(list(receipt.parent.glob("*.json"))), 1)
                self.assertNotIn("PRIVATE", receipt.read_text())
                self.assertEqual(json.loads(receipt.read_text())["execution_id"], record["execution_id"])
                self.assertFalse((package / "scene").exists())
                proc.assert_called_once()
                notice.assert_called_once()
                self.assertEqual(saved.call_count, 2)
                return record["diagnostics"]

    def test_process_and_model_failures(self):
        for code, output, reason in (
            (1, '{"type":"result","error":{"type":"authentication_error","detail":"PRIVATE"}}', "authentication_error"),
            (1, '{"error":"rate_limit_error"}', "rate_limit_error"),
            (9, '{"error":"PRIVATE"}', "cli_nonzero"),
            (0, '{"type":"system","subtype":"init","model":"PRIVATE"}', "missing_result"),
            (0, '{"type":"result","is_error":true}', "result_error"),
            (0, '{"type":"result","subtype":"success","is_error":false}', "init_mismatch"),
            (7, '{PRIVATE', "malformed_json"),
        ):
            with self.subTest(reason=reason):
                diag = self._failure(subprocess.CompletedProcess([], code, output, "PRIVATE"))
                self.assertEqual((diag["returncode"], diag["reason"]), (code, reason))

    def test_malformed_before_billable_result(self):
        data = '{bad\n{"type":"result","total_cost_usd":0.35,"secret":"PRIVATE"}'
        diag = self._failure(subprocess.CompletedProcess([], 1, data, ""))
        self.assertEqual(diag["reason"], "malformed_json")
        self.assertEqual(diag["usage_record"]["cli_estimate_usd"], 0.35)

    def test_timeout_has_no_invented_exit_code(self):
        diag = self._failure(subprocess.TimeoutExpired("PRIVATE", 1800))
        self.assertEqual(diag, {"stage": "cli", "returncode": None, "reason": "cli_timeout"})

    def test_verified_model_without_scene(self):
        events = [{"type":"system","subtype":"init","model":OPUS},
                  {"type":"assistant","message":{"model":OPUS}},
                  {"type":"result","subtype":"success","is_error":False}]
        diag = self._failure(subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events))))
        self.assertIsNone(diag.pop("usage_record")["cli_estimate_usd"])
        self.assertEqual(diag, {"stage":"validate_scene","returncode":0})

    def test_model_mismatch(self):
        events = [{"type":"system","subtype":"init","model":OPUS},
                  {"type":"assistant","message":{"model":"PRIVATE"}},
                  {"type":"result","subtype":"success","is_error":False}]
        diag = self._failure(subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, events))))
        self.assertEqual(diag["reason"], "model_mismatch")

    def test_incomplete_cli_never_reports_success(self):
        args = ["run", "--secret-stdin", "cloud-opus", PLAN, "--windows", "unavailable",
                "--mac", "unavailable", "--three", "test"]
        with patch("sys.argv", args), patch("sys.stdin", io.StringIO("PRIVATE")), \
                patch("instagram_run.cloud_opus", return_value={"status":"generation_failed"}), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as err:
                main()
            self.assertEqual(err.exception.code, 2)
