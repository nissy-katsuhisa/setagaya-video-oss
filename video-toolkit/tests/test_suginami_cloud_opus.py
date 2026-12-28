from datetime import datetime
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from instagram_cloud import Conflict
from instagram_discord import THREAD, notify_cloud_opus
from instagram_ledger import JST
from suginami_cloud_opus import ATTEMPT, INPUTS, cloud_opus
from suginami_opus import OPUS, run


PLAN = "suginami-2026-12-24-1"


class CloudOpus(unittest.TestCase):
    def test_cloud_cli_keeps_only_the_chosen_providers_key(self):
        events = [{"type": "system", "subtype": "init", "model": OPUS},
                  {"type": "assistant", "message": {"model": OPUS}},
                  {"type": "result", "subtype": "success", "is_error": False}]
        with tempfile.TemporaryDirectory() as temp:
            package = Path(temp)
            (package / "opus-brief.md").write_text("scene brief")
            with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key",
                                           "ANTHROPIC_BASE_URL": "https://example.test",
                                           "GEMINI_API_KEY": "other-key",
                                           "CLAUDE_CODE_OAUTH_TOKEN": "another-credential"}, clear=True), \
                    patch("suginami_opus.shutil.which", return_value="/bin/claude"), \
                    patch("suginami_opus.subprocess.run", return_value=SimpleNamespace(
                        returncode=0, stdout="\n".join(map(json.dumps, events)))) as cli:
                self.assertEqual(run(package, cloud_api=True)["execution"], "cloud-anthropic-api")
            self.assertIn("--bare", cli.call_args.args[0])
            env = cli.call_args.kwargs["env"]
            self.assertEqual(env["ANTHROPIC_API_KEY"], "test-key")
            self.assertEqual(set(env), {"ANTHROPIC_API_KEY", "HOME"})
            self.assertNotIn("test-key", (package / "opus-model-provenance.json").read_text())

    def test_losing_the_shared_claim_never_notifies_or_starts_the_model(self):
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
                    patch("suginami_cloud_opus.save", side_effect=Conflict), \
                    patch("suginami_cloud_opus.notify_cloud_opus") as notice, \
                    patch("suginami_cloud_opus.generate_scene") as generate:
                from suginami_cloud_opus import THREE_SHA256

                clock.now.return_value = datetime(2026, 12, 24, 9, 30, tzinfo=JST)
                ledger.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = ("production",)
                digest.return_value = THREE_SHA256
                with self.assertRaises(Conflict):
                    cloud_opus(local, Mock(**{"state.return_value": ({"files": {}}, "v1")}), PLAN, "connection_error", "unavailable", three)
                notice.assert_not_called()
                generate.assert_not_called()

    def test_notice_uses_the_shared_plan_claim_and_only_sends_once(self):
        class Store:
            state_data = {"files": {f"editorial/{PLAN}/v2/{ATTEMPT}": {}}, "discord_deliveries": {}}
            revision = 0

            def state(self):
                return self.state_data, self.revision

            def store_state(self, state, revision):
                if revision != self.revision:
                    raise Conflict
                self.state_data = state
                self.revision += 1

        store = Store()
        with patch("instagram_discord.discord_connection", return_value=("webhook", {})), \
                patch("instagram_discord.discord_request", return_value=(
                    200, {"id": "1579045804511854662", "channel_id": THREAD})) as request:
            self.assertEqual(notify_cloud_opus(store, PLAN)["status"], "sent")
            self.assertEqual(notify_cloud_opus(store, PLAN)["status"], "sent")
        request.assert_called_once()
