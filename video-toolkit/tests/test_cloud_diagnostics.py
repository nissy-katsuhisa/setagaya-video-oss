import contextlib
from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from instagram_ledger import JST
from instagram_run import main
from suginami_cloud_opus import ATTEMPT
from suginami_opus import OPUS


PLAN = "suginami-2026-12-24-1"


class Diagnostics(unittest.TestCase):
    def run_legacy_command(self, status=None):
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp) / "local"
            package = local / "editorial" / PLAN / "v2"
            package.mkdir(parents=True)
            if status:
                (package / ATTEMPT).write_text(json.dumps({"status": status}))
            if status == "scene_completed":
                (package / "opus-model-provenance.json").write_text(json.dumps({
                    "execution": "cloud-anthropic-api", "actual_models": [OPUS], "completed": True,
                }))
                (package / "speech-timing.json").write_text('{"frames": 12}')
            args = ["instagram_run.py", "--local", str(local), "--secret-stdin", "cloud-opus",
                    PLAN, "--windows", "unavailable", "--mac", "unavailable", "--three", "library"]
            out, err = io.StringIO(), io.StringIO()
            with (patch("sys.argv", args), patch("sys.stdin", io.StringIO("PRIVATE")),
                  patch("instagram_run.Storage"), patch("suginami_cloud_opus.ledger") as ledger,
                  patch("suginami_cloud_opus.require_unpublished"),
                  patch("suginami_cloud_opus.selected_plan", return_value={
                      "topic_id": "minutes-example", "planned_date": "2026-12-24"}),
                  patch("suginami_cloud_opus.datetime") as clock,
                  patch("suginami_cloud_opus.render") as render,
                  patch("suginami_cloud_opus.save", return_value={"revision": "new"}) as save,
                  patch("suginami_opus.subprocess.run") as claude,
                  contextlib.redirect_stdout(out), contextlib.redirect_stderr(err)):
                clock.now.return_value = datetime(2026, 12, 24, 9, 30, tzinfo=JST)
                ledger.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = ("production",)
                if status == "scene_completed":
                    main()
                    render.assert_called_once_with(package, 12)
                    save.assert_called_once()
                else:
                    with self.assertRaises(SystemExit) as exit_code:
                        main()
                    self.assertEqual(exit_code.exception.code, 2)
                    render.assert_not_called()
                    save.assert_not_called()
                claude.assert_not_called()
            self.assertNotIn("PRIVATE", out.getvalue() + err.getvalue())
            return json.loads(out.getvalue())["status"]

    def test_cloud_api_cannot_be_started_or_retried(self):
        self.assertEqual(self.run_legacy_command(), "direct_api_disabled")
        for status in ("started", "generation_failed"):
            with self.subTest(status=status):
                self.assertEqual(self.run_legacy_command(status), status)

    def test_preexisting_verified_scene_can_still_be_rendered(self):
        self.assertEqual(self.run_legacy_command("scene_completed"), "rendered")
