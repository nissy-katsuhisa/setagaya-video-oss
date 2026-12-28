from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import instagram_discord as d


class Imports(unittest.TestCase):
    def test_root_wrappers_and_isolated_entry(self):
        toolkit = Path(__file__).resolve().parents[1]
        env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(toolkit)}
        code = ("import instagram_followup,editorial,render;"
                "assert callable(editorial.official_url) and callable(render.media_info)")
        subprocess.run([sys.executable, "-c", code], cwd=toolkit.parent, env=env, check=True)
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "json.py").write_text("raise RuntimeError('shadow')")
            env["PYTHONPATH"] = tmp
            subprocess.run([sys.executable, "-I", str(toolkit / "instagram_followup.py"), "--help"],
                           cwd=tmp, env=env, capture_output=True, check=True)


class EarlyLink(unittest.TestCase):
    def setUp(self):
        day = datetime.now(d.JST).date().isoformat()
        self.plan = f"suginami-{day}-1"
        self.item = dict(plan_id=self.plan, title="fixture", planned_date=day, review_pending=False,
                         published_at=day+"T09:05:00Z", caption="fixture", caption_is_published=True,
                         instagram_url="https://www.instagram.com/reel/fixture/", production_style=d.STYLE,
                         instagram_post_id="12345678901234567")
        self.store = Mock()
        self.store.receipts.return_value = [dict(plan_id=self.plan, media_id=self.item["instagram_post_id"])]
        self.video = "1"*18
        self.link = "2"*18
        self.record = {"video":{"message_id":self.video},"instagram_id":{"message_id":self.link,"status":"sent"}}
        self.state = {"discord_deliveries":{self.plan:self.record},"discord_ready":[self.item]}
        self.store.state.side_effect = lambda: (self.state, "ver")
        self.store.store_state.side_effect = lambda m, r: self.state.update(m)
        self.cost = d.published_cost(self.store,self.plan)
        self.old = d.posting_message(dict(self.item,published_at=None,caption_is_published=False,
                                          review_pending=True),cost=self.cost)
        self.target = d.posting_message(self.item,cost=self.cost)

    def call(self, old, response=200):
        calls = []
        def request(url, *, method, payload=None):
            calls.append(method)
            if self.link in url:
                self.assertEqual(method,"GET")
                return 200,dict(id=self.link,channel_id=d.THREAD,content=self.item["instagram_url"])
            self.assertIn(self.video,url)
            if method=="PATCH":
                self.assertEqual(payload,self.target)
                self.assertNotIn("attachments",payload)
                self.assertIn(self.cost,payload["content"])
                if response!=200:
                    return response,None
            return 200,dict(old if method=="GET" else payload,id=self.video,channel_id=d.THREAD,
                            attachments=[{}])
        with patch.object(d,"discord_request",side_effect=request):
            d.publication_messages(self.store,"fixture",self.item)
        return calls

    def test_patch_draft_once(self):
        self.assertEqual(self.call(self.old),["GET","GET","PATCH"])
        self.assertEqual(self.call(self.old),[])
        self.assertEqual(self.state["discord_deliveries"][self.plan]["publication_details"]["status"],"sent")

    def test_match_records_only(self):
        self.assertEqual(self.call(self.target),["GET","GET"])
        self.assertEqual(self.call(self.target),[])

    def test_unknown_no_retry_or_post(self):
        self.assertEqual(self.call(self.old,504),["GET","GET","PATCH"])
        self.assertEqual(self.call(self.old),[])

    def test_edited_or_unconfirmed(self):
        self.assertEqual(self.call(dict(self.old,edited_timestamp="edited")),["GET","GET"])
        self.assertEqual(self.call(dict(self.old,content="changed")),["GET","GET"])
        self.store.receipts.return_value=[]
        self.assertEqual(self.call(self.old),[])
        self.store.store_state.assert_not_called()

    def test_link_arriving_after_unknown_edit_cannot_replay_patch(self):
        link = self.record.pop("instagram_id")
        with patch.object(d, "discord_request", return_value=(504,None)) as request:
            first = d.publication_messages(self.store,"fixture",self.item)
            current = self.state["discord_deliveries"][self.plan]
            self.assertEqual(current["publication_details"]["status"], "sending")
            current["instagram_id"] = link
            second = d.publication_messages(self.store,"fixture",self.item)
            self.assertEqual(first["status"], "publication_update_pending")
            self.assertEqual(second["status"], "publication_update_pending")
            request.assert_called_once()
            self.assertEqual(request.call_args.kwargs["method"], "PATCH")
