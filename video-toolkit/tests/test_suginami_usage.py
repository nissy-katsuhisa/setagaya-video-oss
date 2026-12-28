import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import instagram_discord as discord
from suginami_opus import OPUS, run
from suginami_usage import cost_line, usage_record


class Usage(unittest.TestCase):
    plan = "suginami-2026-12-28-1"

    def fixture(self, direct):
        result = dict(type="result", subtype="success", is_error=False, total_cost_usd=0.42,
                      usage=dict(input_tokens=17, output_tokens=29, cache_creation_input_tokens=1,
                                 cache_read_input_tokens=2, server_tool_use=dict(web_search_requests=3),
                                 secret="PRIVATE"))
        lines = [{"type": "system", "subtype": "init", "model": OPUS},
                 {"type": "assistant", "message": {"model": OPUS}}, result]
        output = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, lines)), "")
        with TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=True), \
                patch("suginami_opus.cloud_executable", return_value="mock"), \
                patch("suginami_opus.shutil.which", return_value="mock"), \
                patch("suginami_opus.subprocess.run", return_value=output):
            folder = Path(tmp)
            (folder / "opus-brief.md").write_text("fixture")
            run(folder, cloud_api=direct)
            data = (folder / "opus-model-provenance.json").read_bytes()
        self.assertNotIn(b"PRIVATE", data)
        digest = hashlib.sha256(data).hexdigest()
        store = Mock()
        store.blob.return_value = data
        key = f"editorial/{self.plan}/v2/opus-model-provenance.json"
        manifest = {"files": {key: {"size": len(data), "sha256": digest, "chunks": [digest]}}}
        store.state.return_value = manifest, "rev"
        return store, manifest

    def test_local_cli_not_api(self):
        store, manifest = self.fixture(False)
        note = cost_line(store, manifest, self.plan)
        self.assertIn("未確認", note)
        self.assertNotIn("USD", note)

    def test_invalid_and_missing(self):
        for v in (None, True, -1, float("inf"), float("nan"), "0"):
            self.assertIsNone(usage_record({"total_cost_usd": v}, True)["cli_estimate_usd"])
        store, manifest = self.fixture(True)
        store.blob.return_value = b"tampered"
        self.assertIn("不明", cost_line(store, manifest, self.plan))

    def test_one_attachment(self):
        store, manifest = self.fixture(True)
        manifest["discord_ready"] = [dict(plan_id=self.plan, planned_date="2099-12-28",
                                          title="fixture", production_style=discord.STYLE)]
        with (patch.object(discord, "discord_connection", return_value=("url", {"revision": "rev"})),
              patch.object(discord, "site_action", side_effect=[{"status":"configured","waiting": [self.plan]},
                                                               {"status": "claimed", "claim": "c"},
                                                               {"status": "saved"}]),
              patch.object(discord, "approved_attachment", return_value=Path("test")),
              patch.object(discord, "send_attachment", return_value=(None, None, None)) as send):
            discord.notify_discord(store)
        send.assert_called_once()
        text = send.call_args.args[1]["content"]
        for value in ("概算 USD 0.420000", "17/29", "1/2", "3/不明", "料金内訳 不明"):
            self.assertIn(value, text)
        self.assertEqual(discord.published_cost(store, self.plan), cost_line(store, manifest, self.plan))
