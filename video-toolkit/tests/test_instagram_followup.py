from datetime import date
import json
import unittest
from unittest.mock import Mock, patch

import instagram_followup as followup


class Followup(unittest.TestCase):
    def setUp(self):
        self.day = date(2026, 12, 12)
        self.plan = "suginami-2026-12-12-1"
        self.media_id = "180000000000001"
        self.manifest = {"discord_ready": [{
            "plan_id": self.plan, "planned_date": self.day.isoformat(),
            "instagram_post_id": self.media_id, "caption_is_published": True,
        }]}
        self.store = Mock()
        self.store.state.return_value = self.manifest, '"1"'
        self.store.receipts.return_value = [{"plan_id": self.plan, "media_id": self.media_id}]
        self.row = {
            "permalink": "https://instagram.com/reel/example/",
            "published_at": "2026-12-12T09:01:00+00:00",
            "observed_at": "2026-12-12T09:30:00+00:00",
        }

    @patch.object(followup, "D1")
    def test_without_confirmed_receipt_skips_d1_and_updates(self, d1):
        self.store.receipts.return_value = []

        self.assertEqual(followup.run(self.store, self.day), {"status": "no_confirmed_publication"})

        d1.assert_not_called()
        self.store.request.assert_not_called()

    @patch.object(followup, "notify_discord")
    @patch.object(followup, "D1")
    def test_d1_must_confirm_the_published_reel(self, d1, notify):
        d1.return_value.query.return_value = []

        result = followup.run(self.store, self.day, self.plan)

        self.assertEqual(result["status"], "waiting_for_d1_publication")
        self.assertEqual(result["media_id"], self.media_id)
        notify.assert_not_called()
        self.store.request.assert_not_called()

    @patch.object(followup, "sync_dashboard")
    @patch.object(followup, "notify_discord")
    @patch.object(followup, "D1")
    def test_already_reflected_measurement_and_notification_are_reused(self, d1, notify, dashboard):
        d1.return_value.query.return_value = [self.row]
        reflected = {"posts": [{"url": "https://www.instagram.com/reel/example/",
                                "observedAt": self.row["observed_at"]}]}
        self.store.request.side_effect = [(b'{"posts":[]}', {}), (json.dumps(reflected).encode(), {})]

        def record_delivery(*args):
            self.manifest["discord_deliveries"] = {self.plan: {"instagram_id": {"status": "sent"}}}

        notify.side_effect = record_delivery
        result = followup.run(self.store, self.day)
        self.assertTrue(result["dashboard_reflected"])
        self.assertTrue(result["discord_notified"])

        self.store.request.side_effect = None
        self.store.request.return_value = json.dumps(reflected).encode(), {}
        result = followup.run(self.store, date(2026, 12, 13), retry=True)
        self.assertEqual(result["media_id"], self.media_id)
        notify.assert_called_once_with(self.store)
        dashboard.assert_called_once()
