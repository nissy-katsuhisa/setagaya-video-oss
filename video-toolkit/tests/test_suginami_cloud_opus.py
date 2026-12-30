import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from instagram_cloud import Conflict
from instagram_discord import THREAD, notify_astra, notify_cloud_opus
from suginami_cloud_opus import ATTEMPT
from suginami_opus import OPUS, run


PLAN = "suginami-2026-12-24-1"


class CloudOpus(unittest.TestCase):
    def test_windows_and_mac_cli_drops_direct_api_key(self):
        events = [{"type": "system", "subtype": "init", "model": OPUS},
                  {"type": "assistant", "message": {"model": OPUS}},
                  {"type": "result", "subtype": "success", "is_error": False}]
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp)
            (package / "opus-brief.md").write_text("scene brief")
            with (patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test-key"}, clear=True),
                  patch("suginami_opus.shutil.which", return_value="/bin/claude"),
                  patch("suginami_opus.subprocess.run", return_value=SimpleNamespace(
                      returncode=0, stdout="\n".join(map(json.dumps, events)))) as cli):
                self.assertTrue(run(package)["completed"])
            self.assertNotIn("ANTHROPIC_API_KEY", cli.call_args.kwargs["env"])

    def test_notice_uses_the_shared_plan_claim_and_only_sends_once(self):
        for notify, attempt in ((notify_cloud_opus, ATTEMPT), (notify_astra, "codex-astra-attempt.json")):
            with self.subTest(notify=notify.__name__):
                self.check_notice(notify, attempt)

    def check_notice(self, notify, attempt):
        class Store:
            state_data = {"files": {f"editorial/{PLAN}/v2/{attempt}": {}}, "discord_deliveries": {}}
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
            self.assertEqual(notify(store, PLAN)["status"], "sent")
            self.assertEqual(notify(store, PLAN)["status"], "sent")
        request.assert_called_once()
