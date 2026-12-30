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
        if direct:
            # Documents already written by the retired Cloud route remain readable.
            data = json.dumps({"requested_model": OPUS, "actual_models": [OPUS], "completed": True,
                               "execution": "cloud-anthropic-api", "usage_record": usage_record(result, True)}).encode()
        else:
            lines = [{"type": "system", "subtype": "init", "model": OPUS},
                     {"type": "assistant", "message": {"model": OPUS}}, result]
            output = subprocess.CompletedProcess([], 0, "\n".join(map(json.dumps, lines)), "")
            with (TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=True),
                  patch("suginami_opus.shutil.which", return_value="mock"),
                  patch("suginami_opus.subprocess.run", return_value=output)):
                folder = Path(tmp)
                (folder / "opus-brief.md").write_text("fixture")
                run(folder)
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

    def test_cumulative_and_partial_results(self):
        from suginami_usage import recover_usage
        event = {"type":"result", "modelUsage":{"a":{"costUSD":0.1}, "b":{"costUSD":0.3}, "c":{}}}
        raw = json.dumps(event)
        self.assertAlmostEqual(recover_usage(raw.encode())["partial_usd"], 0.4)
        event["total_cost_usd"] = 0.7
        combined = recover_usage(raw + "\n" + json.dumps(event) + "\n" + json.dumps(event))
        self.assertEqual(combined["cli_estimate_usd"], 0.7)
        self.assertEqual(combined["model_count"], 3)
        self.assertIsNone(combined["partial_usd"])

    def test_distinct_failures(self):
        from suginami_usage import failed_cost
        known = dict(execution_id="A", usage_record={"route":"direct_api","cli_estimate_usd":0.25})
        other = dict(execution_id="B", usage_record={"route":"direct_api","partial_usd":0.15})
        for route in ("cli_unverified", None):
            unverified = dict(execution_id="D", usage_record={"route":route,"cli_estimate_usd":0.5})
            self.assertNotIn("USD", failed_cost([unverified]))
        text = failed_cost([known, other, known, dict(execution_id="C")])
        self.assertIn("3実行", text)
        self.assertIn("0.400000", text)
        self.assertIn("全額不明", text)

    def test_only_update_existing_failure_notice(self):
        store, manifest = self.fixture(True)
        provenance = store.blob.return_value
        mid = "123456789012345678"
        receipt = dict(plan_id=self.plan, execution_id="1"*32, usage_record={"route":"direct_api","cli_estimate_usd":0.15})
        data = json.dumps(receipt).encode()
        digest = hashlib.sha256(data).hexdigest()
        key = f"editorial/{self.plan}/v2/failed-usage/" + receipt["execution_id"] + ".json"
        manifest["files"][key] = {"sha256":digest, "chunks":[digest], "size":len(data)}
        store.blob.side_effect = lambda sha: data if sha == digest else provenance
        line = cost_line(store, manifest, self.plan)
        self.assertIn("失敗分", line)
        self.assertIn("0.150000", line)
        self.assertIn("0.420000", line)
        with (patch.object(discord, "discord_connection", return_value=("test", {})),
              patch.object(discord, "discord_request", return_value=(200, {"channel_id":discord.THREAD,
                                                                            "id":mid})) as req):
            def update():
                return discord.update_cloud_failure(store, self.plan, receipt["execution_id"])
            self.assertEqual(update(), "pending")
            manifest["discord_deliveries"] = {self.plan:{"cloud_opus":{"message_id":mid,"status":"sent"}}}
            self.assertEqual(update(), "updated")
            req.assert_called_once()
            self.assertEqual(req.call_args.kwargs["method"], "PATCH")
            self.assertIn("/messages/" + mid + "?", req.call_args.args[0])
            self.assertIn("0.150000", req.call_args.kwargs["payload"]["content"])
